#!/usr/bin/env python3
"""The six-test-deck proof run (work unit U34): the live price, the owner's go, then the six decks.

    python3 tools/proof_runs.py --box-id                     print this computer's id, for the settings file
    python3 tools/proof_runs.py --settings FILE --price      read the live price, show one number, open test_decks_go
    python3 tools/proof_runs.py --settings FILE --run        after the owner's go: run the six decks, write the rows

The six runs (Spec 02 R44): a 10-slide simple deck, the selling deck with pages and video, and a
100-slide Signature deck with everything - each through OpenClaw and through claude-nine, each in
ultra. The selling deck is the shortest talk that builds one: 30 minutes gives 45 slides (the plan
lane's floor from 20 to 45 minutes), which is the ~40-slide selling shape the spec names. One of
the six (signature-100-claude-nine) is forced onto OpenRouter only, so the 402 path and the
balance to keep are measured.

The owner's go is the `test_decks_go` decision (person only: the 15 minute timer never answers it).
It opens with the one price number in its question: "The six test decks will cost about $X. Go?".
NO DECK STARTS until that answer is recorded: `--run` does nothing while decisions.jsonl holds no
answered `test_decks_go`. The results file opens with the price line, the time it was shown and the
time of the owner's recorded go, then one row per run.

The settings file has the same shape as tests/U2/settings.example.json: `operator_box_id` names
this computer (`--box-id` prints it). Run on the operator box only: any other box, or no readable
id, exits before any call with the exact line

    Proof runs only on the operator box.

Python 3.9; standard library only.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

HERE = Path(__file__).resolve().parent
RUN_DIR = HERE.parent                       # .../presentations/scripts/runner
SCRIPTS = RUN_DIR.parent                    # .../presentations/scripts
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import decisions as decisions_module  # noqa: E402
from runner import interview_helpers, ledger as ledger_module, money, writer_client  # noqa: E402
from runner.decisions import Decisions  # noqa: E402
from runner.run_folder import RunFolder, save as save_file  # noqa: E402
from runner.unit_api import LANES  # noqa: E402

RESULTS = RUN_DIR / "results" / "proof-six-decks.json"
REFUSAL = "Proof runs only on the operator box."
DECISION_ID = "test_decks_go"
WHOLE_RUN_TARGET_SECONDS = 60 * 60      # 03 section 8: working goal, under 60 minutes
EVERYTHING = "script,voice,video,sales_checkout,vsl_page,workbook,infographic,emails,motion"

# The six runs of 02 R44, in their order. `minutes` is the talk length the plan lane turns into the
# run's slides (plan_lane.slide_count_from_minutes); `slides` is that count, so the price and the
# plan lane build the same deck. 30 minutes gives 45 slides (the plan lane's floor for any talk
# over 20 minutes), the closest the plan lane builds to the spec's ~40-slide selling deck.
SIX = (
    {"run": "simple-10-openclaw", "slides": 10, "kind": "simple", "door": "openclaw",
     "mode": "ultra", "openrouter_only": False, "minutes": "8", "deliverables": ""},
    {"run": "simple-10-claude-nine", "slides": 10, "kind": "simple", "door": "claude-nine",
     "mode": "ultra", "openrouter_only": False, "minutes": "8", "deliverables": ""},
    {"run": "selling-45-openclaw", "slides": 45, "kind": "selling", "door": "openclaw",
     "mode": "ultra", "openrouter_only": False, "minutes": "30",
     "deliverables": "video,sales_checkout,vsl_page"},
    {"run": "selling-45-claude-nine", "slides": 45, "kind": "selling", "door": "claude-nine",
     "mode": "ultra", "openrouter_only": False, "minutes": "30",
     "deliverables": "video,sales_checkout,vsl_page"},
    {"run": "signature-100-openclaw", "slides": 100, "kind": "signature", "door": "openclaw",
     "mode": "ultra", "openrouter_only": False, "minutes": "77", "deliverables": EVERYTHING},
    {"run": "signature-100-claude-nine", "slides": 100, "kind": "signature", "door": "claude-nine",
     "mode": "ultra", "openrouter_only": True, "minutes": "77", "deliverables": EVERYTHING},
)

# --------------------------------------------------------------------------------------------------
# the operator box (the same fingerprint as measure_writers.py, not copied)
# --------------------------------------------------------------------------------------------------

def _measure_writers() -> Any:
    spec = importlib.util.spec_from_file_location("measure_writers", HERE / "measure_writers.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def box_id() -> str:
    """A fingerprint of this Mac's hardware id. "" anywhere else: the operator box is a Mac."""
    return _measure_writers().box_id()


def read_settings(path: Optional[str]) -> dict:
    try:
        settings = json.loads(Path(path or "").read_text(encoding="utf-8"))
        return settings if isinstance(settings, dict) else {}
    except (OSError, ValueError):
        return {}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")

# --------------------------------------------------------------------------------------------------
# the live price of all six runs, as one number
# --------------------------------------------------------------------------------------------------

def answers_for(spec: Mapping[str, Any]) -> Dict[str, Any]:
    """The answers the cost helper sums for one run, in its shape (the plan screen's own)."""
    return {"presentation_type": "signature" if spec["kind"] == "signature" else "from_scratch",
            "duration_min": spec["minutes"], "deliverables": spec["deliverables"],
            "teaching_steps": []}


def guess_for(spec: Mapping[str, Any], per_picture: float) -> float:
    """One run's cost guess in dollars: the R7 formula at the count the plan lane really builds."""
    return money.cost_guess(interview_helpers.plan_counts(answers_for(spec)), float(per_picture))


def price_of_six(reader: Optional[Callable[[], Any]] = None, today: Any = None) -> Dict[str, Any]:
    """Read the live price of all six runs and sum their guesses into one line shown to the owner."""
    price = money.read_picture_price(reader or interview_helpers.picture_price, today=today)
    per_run = {spec["run"]: round(guess_for(spec, price.per_picture), 4) for spec in SIX}
    total = round(sum(per_run.values()), 4)
    return {"price_line": "The six test decks will cost about $%.2f." % total,
            "total_usd": total, "per_run": per_run, "per_picture": price.per_picture,
            "live": bool(price.live), "seen_on": price.seen_on,
            "note": money.plan_price_line(price)}


def go_question(price_line: str) -> str:
    """The `test_decks_go` question, the one price number in plain words (04 Part 4)."""
    return price_line.rstrip(".") + ". Go?"

# --------------------------------------------------------------------------------------------------
# the results file
# --------------------------------------------------------------------------------------------------

def write_results(path: Any, doc: Mapping[str, Any]) -> Path:
    """Written beside, then renamed, so a crash never leaves half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    os.replace(part, path)
    return path


def load_results(path: Any) -> Dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def ensure_proof_folder(proof_dir: Any) -> Path:
    """The proof's own small run folder: RUN.json for the decision book, nothing to build."""
    root = Path(proof_dir)
    if not (root / "RUN.json").is_file():
        root.mkdir(parents=True, exist_ok=True)
        RunFolder.create(root, run="proof-six-decks", title="Six test decks", asked=[])
    return root


def show_price(proof_dir: Any, results_path: Any, reader: Optional[Callable[[], Any]] = None,
               today: Any = None, now: Optional[str] = None) -> Dict[str, Any]:
    """Read the live price, write the results opening, and open test_decks_go once (person only)."""
    price = price_of_six(reader, today)
    book = Decisions(ensure_proof_folder(proof_dir))
    if book.get(DECISION_ID, "run") is None:      # price shown once; the decision is opened once
        book.open(DECISION_ID, "run", go_question(price["price_line"]),
                  [{"key": "A", "label": "Go"}, {"key": "B", "label": "Not yet"}], recommended="A")
    doc = load_results(results_path)
    if not doc:
        doc = {"price_line": price["price_line"], "price_shown_at": now or now_iso(), "go_at": None,
               "total_usd": price["total_usd"], "per_run": price["per_run"],
               "per_picture": price["per_picture"], "live": price["live"],
               "price_note": price["note"], "runs": []}
        write_results(results_path, doc)
    return doc


def go_time(proof_dir: Any) -> Optional[str]:
    """When the owner said yes to test_decks_go, or None. Only a person's own answer counts."""
    rec = Decisions(proof_dir).get(DECISION_ID, "run")
    if not rec or rec.get("state") != "answered":
        return None
    if str(rec.get("answer") or "").strip().lower() not in ("a", "go", "yes"):
        return None
    return rec.get("answered_at")

# --------------------------------------------------------------------------------------------------
# one row per run
# --------------------------------------------------------------------------------------------------

def row_passed(row: Mapping[str, Any]) -> bool:
    """U34-AT44: a row with a missing deliverable, an open check failure or no signature is a fail."""
    deliveries = row.get("deliverables") or []
    if not deliveries or any(not item.get("path") or not item.get("bytes") for item in deliveries):
        return False
    if int(row.get("checks_failed") or 0):
        return False
    return bool(row.get("signature"))


def row_for(spec: Mapping[str, Any], facts: Mapping[str, Any],
            guess: Optional[float] = None) -> Dict[str, Any]:
    """The results row for one run: what U34-AT44 asks every row to list."""
    row: Dict[str, Any] = {
        "run": spec["run"], "slides": spec["slides"], "door": spec["door"], "mode": spec["mode"],
        "openrouter_only": bool(spec["openrouter_only"]),
        "deliverables": [dict(item) for item in (facts.get("deliverables") or [])],
        "wall_time_seconds": facts.get("wall_time_seconds"),
        "target_seconds": WHOLE_RUN_TARGET_SECONDS,
        "cost_usd": facts.get("cost_usd"),
        "cost_guess_usd": facts.get("cost_guess_usd", guess),
        "restarts": int(facts.get("restarts") or 0),
        "decisions": int(facts.get("decisions") or 0),
        "top_width": facts.get("top_width"),
        "peak_memory_bytes": facts.get("peak_memory_bytes"),
        "kie_seconds_per_picture": dict(facts.get("kie_seconds_per_picture") or {}),
        "credits_per_slide": facts.get("credits_per_slide"),
        "voice_seconds_per_slide": facts.get("voice_seconds_per_slide"),
        "checks_failed": int(facts.get("checks_failed") or 0),
        "signature": facts.get("signature"),
    }
    if spec["door"] == "claude-nine":
        row["router_highest_clean_width"] = facts.get("router_highest_clean_width")
    if spec["openrouter_only"]:
        row["balance_at_start"] = facts.get("balance_at_start")
        row["not_enough_money_replies"] = int(facts.get("not_enough_money_replies") or 0)
    row["passed"] = row_passed(row)
    return row

# --------------------------------------------------------------------------------------------------
# reading a finished run folder
# --------------------------------------------------------------------------------------------------

def _seconds_between(first: str, last: str) -> Optional[float]:
    try:
        return round((datetime.fromisoformat(last) - datetime.fromisoformat(first)).total_seconds(), 1)
    except (TypeError, ValueError):
        return None


def _is_check_unit(unit: str) -> bool:
    """A check unit's name: copy_check/..., picture_check/..., infographic_check/...."""
    return unit.split("/", 1)[0].endswith("_check")


def _unit_states(lines: List[Mapping[str, Any]]) -> Dict[str, str]:
    """Each unit's state at the end of the ledger, by the ledger's own one rule."""
    states: Dict[str, str] = {}
    for line in lines:
        unit = line.get("unit")
        if unit:
            states[str(unit)] = ledger_module.state_after(states.get(str(unit), "waiting"), line["event"])
    return states


def _usd_per_credit(run_dir: Path) -> float:
    """The credit rate the run's plan/cost.json was written with (0.0 when it is missing)."""
    try:
        data = json.loads((run_dir / "plan" / "cost.json").read_text(encoding="utf-8"))
        return float(data.get("usd_per_credit") or 0.0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0


def openrouter_balance(openrouter_key: str, base: str = "https://openrouter.ai/api/v1",
                       opener: Optional[Callable[..., Any]] = None) -> Optional[float]:
    """The key's OpenRouter credit left, or None when it cannot be read. Reads nothing when no key."""
    if not openrouter_key:
        return None
    url = base.rstrip("/") + "/credits"
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + openrouter_key}, method="GET")
    try:
        open_url = opener or writer_client._open_keyed   # shared safe_http: a key never follows a redirect
        with open_url(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        inner = data.get("data") if isinstance(data, Mapping) else None
        if isinstance(inner, Mapping):
            total, used = inner.get("total_credits"), inner.get("total_usage")
            if isinstance(total, (int, float)) and isinstance(used, (int, float)):
                return round(float(total) - float(used), 4)
            if isinstance(inner.get("balance"), (int, float)):
                return round(float(inner["balance"]), 4)
    except Exception:  # noqa: BLE001 -- a balance that cannot be read is None, never a failed run
        return None
    return None


def router_token() -> str:
    """The local router's sign-in token for the claude-nine door (R37: its plain-call door may ask
    for it). Read at run time from the host's own helper; never printed, saved or logged."""
    token = os.environ.get("NINEROUTER_API_KEY", "").strip()
    if token:
        return token
    try:
        settings = json.loads((Path.home() / ".claude-nine" / "settings.json").read_text(encoding="utf-8"))
        helper = str(settings.get("apiKeyHelper") or "").strip()
    except (OSError, ValueError, AttributeError, TypeError):
        helper = ""
    if not helper:
        return ""
    expanded = os.path.expanduser(helper)
    if Path(expanded).is_file():
        argv = ["sh", expanded]
    else:
        argv = shlex.split(helper)
        if not argv or not Path(argv[0]).is_file():
            return ""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def _openclaw_door_box():
    """The OpenClaw door's writer box even from inside a claude-nine session.

    detect_box(host="openclaw") still answers claude-nine when ANTHROPIC_BASE_URL points at the
    loopback router (R37), so the two claude-nine-only env names are left out for this door.
    """
    env = {key: value for key, value in os.environ.items()
           if key not in ("ANTHROPIC_BASE_URL", "PRESENTATION_HOST")}
    return writer_client.detect_box(host="openclaw", env=env)


class _NotEnoughMoney:
    """Wraps a writer transport and counts every 402 ('not enough money') reply it gets back."""

    def __init__(self, inner: Any) -> None:
        self.inner, self.count = inner, 0

    def open(self, request: Mapping[str, Any], timeout: Optional[float] = None) -> Any:
        try:
            return self.inner.open(request, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 -- counted, then handed on unchanged
            if getattr(exc, "code", None) == 402:
                self.count += 1
            raise


def with_guard_cost(facts: Mapping[str, Any], guard: Any) -> Dict[str, Any]:
    """The run's cost from its money guard: the ledger's done/failed spend plus writer usage.

    WriterClient records each paid writing call's dollars in the same guard, so the guard's
    spend is the one run total. Do not add it to the ledger total as well.
    """
    out = dict(facts)
    spend = round(float(getattr(guard, "spend", 0.0) or 0.0), 6)
    if spend:
        out["cost_usd"] = spend
    return out


def facts_from_run(run_dir: Any, spec: Mapping[str, Any]) -> Dict[str, Any]:
    """What the run folder's ledger and delivery folder say about one finished run."""
    root = Path(run_dir)
    lines = ledger_module.read_lines(root / "ledger.jsonl")
    stamps = [line["t"] for line in lines if line.get("t")]
    active = top = 0
    restarts = decisions = 0
    cost_usd = credits = 0.0
    pictures: Dict[str, List[float]] = {}
    voice: List[float] = []
    started_at: Dict[str, str] = {}
    models: Dict[str, str] = {}
    for line in lines:
        event, unit = line.get("event"), str(line.get("unit") or "")
        if event == "started":
            active += 1
            top = max(top, active)
            started_at[unit] = str(line.get("t") or "")
        elif event in ("done", "failed", "lost", "rung_up", "skipped_done"):
            active = max(0, active - 1)
        if event == "runner_restarted":
            restarts += 1
        elif event == "decision_opened":
            decisions += 1
        elif event in ("submitting", "submitted") and unit:
            if line.get("model"):
                models[unit] = str(line["model"])
            # Pictures start their KIE clock at submitted; the voice lane answers in the same call as
            # its submitting line (no submitted line at all), so its clock starts at submitting.
            if event == "submitted" and line.get("tag"):
                started_at[unit] = str(line.get("t") or "")
            elif event == "submitting" and unit.startswith("voice/"):
                started_at[unit] = str(line.get("t") or "")
        elif event in ("done", "failed"):
            # A failed try can still have spent (a picture re-sent then given up on): both carry the money.
            cost_usd = round(cost_usd + float(line.get("dollars") or 0.0), 6)
            credits = round(credits + float(line.get("credits") or 0.0), 6)
            if event == "done":
                elapsed = _seconds_between(started_at.get(unit, ""), line.get("t", ""))
                if elapsed is not None and unit.startswith("picture/"):
                    pictures.setdefault(models.get(unit) or str(line.get("model") or "the picture model"),
                                        []).append(elapsed)
                elif elapsed is not None and unit.startswith("voice/"):
                    voice.append(elapsed)
    slides = int(spec["slides"])
    delivery = root / "delivery"
    deliverables = [{"path": f"delivery/{p.name}", "bytes": p.stat().st_size}
                    for p in sorted(delivery.glob("*")) if p.is_file()] if delivery.is_dir() else []
    states = _unit_states(lines)
    checks_failed = sum(1 for unit, state in states.items() if _is_check_unit(unit) and state != "done")
    usd = cost_usd + credits * _usd_per_credit(root)
    return {
        "deliverables": deliverables,
        "wall_time_seconds": _seconds_between(stamps[0], stamps[-1]) if len(stamps) > 1 else None,
        "cost_usd": round(usd, 6) if usd else None,
        "restarts": restarts, "decisions": decisions, "top_width": top or None,
        "kie_seconds_per_picture": {name: round(sum(v) / len(v), 2) for name, v in pictures.items()},
        "credits_per_slide": round(credits / slides, 4) if credits and slides else None,
        "voice_seconds_per_slide": round(sum(voice) / len(voice), 2) if voice else None,
        "checks_failed": checks_failed,
    }

# --------------------------------------------------------------------------------------------------
# after the owner's go: the six decks
# --------------------------------------------------------------------------------------------------

def _tick_lanes() -> Mapping[str, Any]:
    from runner import run_folder

    return run_folder._TICK_LANES


def intake_for(spec: Mapping[str, Any]) -> Dict[str, Any]:
    """The finished-intake answers one of the six runs is made from."""
    return {
        "deck_type": "presentation",
        "presentation_type": "signature" if spec["kind"] == "signature" else "from_scratch",
        "title": "Proof deck: %s" % spec["run"], "topic": "A calm, clear week for a busy owner",
        "audience": "Busy owners", "goal": "Book a call", "cta_action": "Book a free planning call",
        "tone": "Inspirational", "duration_min": spec["minutes"], "run_mode": spec["mode"],
        "pick_for_me": "no", "deliverables": spec["deliverables"], "look": "a",
        "people_in_pictures": "no_people", "picture_model": "sunburst", "brand_primary": "none",
        "named_methodology": "The Calm Week Method",
        "transformation_promise": "A calmer week in about 2 weeks.",
    }


def make_run_folder(spec: Mapping[str, Any], run_dir: Any) -> Path:
    """Make the run folder for one of the six once; a second start leaves it exactly as it is."""
    root = Path(run_dir)
    if (root / "RUN.json").is_file():
        return root
    root.mkdir(parents=True, exist_ok=True)
    part = root / ".intake.json"
    part.write_text(json.dumps(intake_for(spec), indent=1) + "\n", encoding="utf-8")
    ticks = [t.strip() for t in str(spec["deliverables"]).split(",") if t.strip()]
    wanted = {"plan", "deck"}
    for tick in ticks:
        wanted.update(_tick_lanes().get(tick, ()))
    RunFolder.create(root, run=spec["run"], title="Proof deck: %s" % spec["run"],
                     asked=[lane for lane in LANES if lane in wanted], mode=spec["mode"],
                     models={}, pin={"intake.json": part}, pick_for_me=False, deliverables=ticks)
    part.unlink()
    return root


def run_one_real(spec: Mapping[str, Any], run_dir: Any) -> Dict[str, Any]:
    """Run one deck with the real runner, in this process, and read its facts back."""
    from runner.money import MoneyGuard
    from runner.runner import Runner, discover_lanes
    from runner.safe_width import SafeWidth
    from runner.writer_client import Box, HttpTransport, WriterClient

    root = make_run_folder(spec, run_dir)
    price = money.read_picture_price(interview_helpers.picture_price)
    guess = round(guess_for(spec, price.per_picture), 4)
    try:
        rate = float(interview_helpers._kie().load_price_evidence().get("usd_per_credit") or 0.0)
    except Exception:  # noqa: BLE001 -- no written-down rate: the guard still counts dollars
        rate = 0.0
    save_file(root, "plan/cost.json", json.dumps(
        {"guess": guess, "usd_per_credit": rate, "line": ""}, indent=2) + "\n")
    balance = None
    if spec["openrouter_only"]:
        found = _openclaw_door_box()
        box = Box(kind="openclaw", openrouter_key=found.openrouter_key, openrouter_base=found.openrouter_base)
        balance = openrouter_balance(box.openrouter_key, box.openrouter_base)
        transport: Any = _NotEnoughMoney(HttpTransport())
        client = WriterClient(box=box, transport=transport, mode=spec["mode"])
    elif spec["door"] == "claude-nine":
        box = writer_client.detect_box(host="claude-nine")
        box.router_token = box.router_token or router_token()   # R37: the router's plain-call door
        client = WriterClient(box=box, mode=spec["mode"])
    else:
        client = WriterClient(box=_openclaw_door_box(), mode=spec["mode"])
    width = SafeWidth()
    guard = MoneyGuard(guess, usd_per_credit=rate)
    runner = Runner(root, modules=discover_lanes(), writers=client, provider_limit=client,
                    safe_width=width, money=guard)
    runner.run()
    facts = with_guard_cost(facts_from_run(root, spec), guard)
    facts["cost_guess_usd"] = guess
    facts["peak_memory_bytes"] = width.report().get("peak_memory_bytes")
    if spec["openrouter_only"]:
        facts["balance_at_start"] = balance
        facts["not_enough_money_replies"] = transport.count
    if spec["door"] == "claude-nine":
        widest = [getattr(m, "highest_clean", 0) for m in getattr(client, "_managers", {}).values()]
        facts["router_highest_clean_width"] = max(widest) if widest else None
    return facts


def run_after_go(proof_dir: Any, runs_dir: Any, results_path: Any,
                 run_one: Optional[Callable[[Mapping[str, Any], Path], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Run the six decks when, and only when, the owner's go is recorded. No go: nothing starts."""
    got = go_time(proof_dir)
    if not got:
        return {"started": False, "go_at": None, "runs": [],
                "reason": "The owner has not said go to test_decks_go yet, so no deck was started."}
    doc = load_results(results_path)
    doc["go_at"] = got
    rows: List[Dict[str, Any]] = []
    runner = run_one or run_one_real
    for spec in SIX:
        facts = runner(spec, Path(runs_dir) / spec["run"])
        rows.append(row_for(spec, facts, guess=(doc.get("per_run") or {}).get(spec["run"])))
        doc["runs"] = rows
        write_results(results_path, doc)
    return {"started": True, "go_at": got, "runs": rows}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--settings", help="the settings file that names the operator box")
    parser.add_argument("--box-id", action="store_true", help="print this computer's id and stop")
    parser.add_argument("--proof-dir", help="folder for the proof's test_decks_go decision")
    parser.add_argument("--runs-dir", help="folder holding the six run folders")
    parser.add_argument("--results", default=str(RESULTS), help="the results file to write")
    parser.add_argument("--price", action="store_true", help="read the live price, show it, open test_decks_go")
    parser.add_argument("--run", action="store_true", help="after the owner's go: run the six decks")
    args = parser.parse_args(argv)
    mine = box_id()
    if args.box_id:
        print(mine or "This computer has no id I can read, so it cannot be the operator box.")
        return 0
    settings = read_settings(args.settings)
    if not mine or mine != settings.get("operator_box_id"):
        print(REFUSAL)
        return 2
    if not args.proof_dir:
        print("Name the proof folder with --proof-dir.")
        return 2
    proof, results = Path(args.proof_dir), Path(args.results)
    if args.price:
        doc = show_price(proof, results)
        print(doc["price_line"])
        if doc.get("price_note"):
            print(doc["price_note"])
        print("It is written in %s. Answer test_decks_go there to start the six decks." % results)
        return 0
    if args.run:
        answer = run_after_go(proof, Path(args.runs_dir or proof / "runs"), results)
        if not answer["started"]:
            print(answer["reason"])
            return 2
        print("Six test decks run; the results are in %s." % results)
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
