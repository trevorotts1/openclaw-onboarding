"""The run folder: everything one run knows, so a brand-new session can finish it from the folder alone.

    RunFolder.create(path, run="run-1", title="...", asked=["deck"], pin={"rules.json": source})

    with RunFolder(path) as folder:                 # RunBusy if a live runner has it
        folder.resume(units)                        # units: (lane, unit) pairs
        while work_is_left:
            folder.tick(wait_s=1)                   # ledger lines, units.json, RESUME.md
        folder.update(state="done")
"""
from __future__ import annotations

import fcntl
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple, Union

from . import ledger as _ledger

RUN_STATES = ("asking", "working", "working_and_waiting_on_you", "done", "stopped_by_you")
FOLDERS = ("plan", "copy", "prompts", "renders", "checks", "speech", "audio", "clips", "pages", "extras", "delivery")
RESUME_EVERY_S = 240  # the promise is 5 minutes; this leaves room for a slow turn of the main loop

_RIGHT_NOW = {
    "asking": "I am still asking you questions.",
    "working": "I am building it.",
    "working_and_waiting_on_you": "I am building it, and I need one answer from you.",
    "done": "It is finished.",
    "stopped_by_you": "You asked me to stop.",
}
_NEXT_STEP = {
    "asking": "Finish the questions. Then tap Build it.",
    "working": "Start the runner on this folder, or leave it alone if it is running. It needs nothing else. "
               "It picks up at the same spot, and finished work is not done again.",
    "working_and_waiting_on_you": "Answer the open question. Everything else keeps going. If the runner is not "
                                  "running, start it on this folder. It needs nothing else.",
    "done": "Nothing. Your files are in the delivery folder.",
    "stopped_by_you": "Everything made so far is kept. To go on, start the runner on this folder again.",
}


class RunBusy(RuntimeError):
    """A live runner already has this run. Leave it to that one."""


def save(root: Path, file: str, data: Union[str, bytes]) -> Path:
    """Write one file inside a run folder by rename, so nobody ever reads half a file."""
    root = Path(root).resolve(strict=True)  # a run folder someone deleted stays deleted: its runner stops here
    target = (root / file).resolve()
    if root not in target.parents:
        raise ValueError(f"{file} is outside the run folder")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, part = tempfile.mkstemp(dir=target.parent, prefix=".", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data.encode() if isinstance(data, str) else data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(part, target)
    except BaseException:
        Path(part).unlink(missing_ok=True)
        raise
    return target


def start_detached(argv: List[str], run_dir: Path) -> subprocess.Popen:
    """Start the runner so it outlives the session that started it. Its output goes to runner.log."""
    with open(Path(run_dir) / "runner.log", "ab") as log:
        return subprocess.Popen(argv, cwd=run_dir, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                start_new_session=True)


class RunFolder:
    def __init__(self, path: Path) -> None:
        self.path = Path(path).resolve()
        self.run: Dict[str, Any] = self._read_run()
        self.ledger: Optional[_ledger.Ledger] = None
        self._seen: Any = None
        self._lanes: Any = None
        self._resume_at: Any = None

    @classmethod
    def create(cls, path: Path, *, run: str, title: str = "", asked: Iterable[str] = (), mode: Optional[str] = None,
               models: Optional[Mapping[str, Any]] = None, pin: Optional[Mapping[str, Path]] = None,
               pick_for_me: Optional[bool] = None, deliverables: Optional[Iterable[str]] = None) -> "RunFolder":
        """Make a new run. `asked` names the lanes the person chose.

        `pin` copies the rule files into plan/. The run reads only that copy, so a repo update never changes it.
        `pick_for_me` is the plan screen's timer choice; left out when nobody recorded one.
        `deliverables` is the person's own ticks, recorded when the start made the run from
        the interview; left out when nobody recorded any (an empty list means: asked for
        no pieces, as a Signature record does).
        """
        path = Path(path).resolve()
        if (path / "RUN.json").exists():
            raise FileExistsError(f"there is already a run in {path}")
        for name in FOLDERS:
            (path / name).mkdir(parents=True, exist_ok=True)
        for name, source in (pin or {}).items():
            save(path, f"plan/{name}", Path(source).read_bytes())
        # RUN.json goes last: a half-made folder is not a run, and create() can be called on it again.
        run_data: Dict[str, Any] = {
            "run": run, "title": title, "created": _ledger.now().isoformat(timespec="seconds"), "state": "asking",
            "asked": list(asked), "mode": mode, "models": dict(models or {})}
        if pick_for_me is not None:
            run_data["pick_for_me"] = bool(pick_for_me)
        if deliverables is not None:
            run_data["deliverables"] = list(deliverables)
        save(path, "RUN.json", json.dumps(run_data, indent=1))
        folder = cls(path)
        with folder:
            pass  # closing it writes units.json and RESUME.md
        return folder

    # --- one runner at a time ------------------------------------------------------------------------------------

    def __enter__(self) -> "RunFolder":
        # flock, not presentation_job/lease.py: the system frees it the moment its owner dies, even when a container
        # restart hands the old process number to someone else, and it never takes a run from a live owner that slept.
        # shortcut: no Windows (no fcntl there, same as the shared picture counter); add msvcrt.locking if that is built.
        self._lock = os.open(self.path / "runner.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.ftruncate(self._lock, 0)
            os.write(self._lock, f"{os.getpid()}\n".encode())
            self.run = self._read_run()
            self.ledger = _ledger.Ledger(self.path)
        except BlockingIOError:
            os.close(self._lock)
            raise RunBusy("This run already has a runner working on it.") from None
        except BaseException:
            os.close(self._lock)
            raise
        return self

    def __exit__(self, *exc: Any) -> None:
        try:
            self.ledger.close()
            self._refresh(force=True)
        finally:
            self.ledger = None
            os.close(self._lock)

    # --- what the runner's main loop calls -----------------------------------------------------------------------

    def resume(self, units: Iterable[Tuple[str, str]]) -> None:
        """Call once at every start, first or not. Finished work is skipped; paid tasks are kept to be asked about."""
        for lane, unit in units:
            self.ledger.declare(lane, unit)
        self.ledger.recover()
        self._refresh(force=True)

    def tick(self, wait_s: float = 0.0) -> None:
        """One turn of the main loop: write the waiting events, then bring units.json and RESUME.md up to date."""
        self.ledger.drain(wait_s)
        self._refresh()

    def write(self, file: str, data: Union[str, bytes]) -> Path:
        return save(self.path, file, data)

    def update(self, **changes: Any) -> None:
        """Change RUN.json. `done` is refused until every unit's last line says done and its file is there."""
        if self.ledger is None:
            raise RuntimeError("open the run first: with RunFolder(path) as folder")
        state = changes.get("state", self.run["state"])
        if state not in RUN_STATES:
            raise ValueError(f"not a run state: {state}")
        units = self.ledger.units
        if changes.get("state") == "done" and not (units and all(self.ledger.is_done(unit) for unit in units)):
            raise ValueError("the run is not done: a unit is unfinished or its file is gone")
        self.run.update(changes)
        save(self.path, "RUN.json", json.dumps(self.run, indent=1))
        self._refresh(force=True)

    # --- the two views -------------------------------------------------------------------------------------------

    def _read_run(self) -> Dict[str, Any]:
        return json.loads((self.path / "RUN.json").read_text(encoding="utf-8"))

    def _refresh(self, force: bool = False) -> None:
        units, now = self.ledger.units, _ledger.now()
        if force or self._seen != self.ledger.changes or not (self.path / "units.json").exists():
            save(self.path, "units.json",
                 json.dumps({"run": self.run["run"], "t": now.isoformat(timespec="seconds"), "units": units}, indent=1))
            self._seen = self.ledger.changes
        states: Dict[str, List[str]] = {}
        for rec in units.values():
            states.setdefault(rec["lane"], []).append(rec["state"])
        lanes = {lane: (set(s) != {"waiting"}, set(s) == {"done"}, "asking" in s) for lane, s in states.items()}
        due = self._resume_at is None or not 0 <= (now - self._resume_at).total_seconds() < RESUME_EVERY_S
        if force or due or lanes != self._lanes or not (self.path / "RESUME.md").exists():
            save(self.path, "RESUME.md", self._resume_text(states, now))
            self._lanes, self._resume_at = lanes, now

    def _resume_text(self, states: Dict[str, List[str]], now: Any) -> str:
        """Plain words: a person may read this. No codes, no file paths, no model names."""
        units = self.ledger.units
        named = {state: [_plain(unit) for unit, rec in units.items() if rec["state"] == state]
                 for state in _ledger.UNIT_STATES}
        state = self.run["state"]
        text = [f"# {self.run['title'] or 'Your presentation'}: where it stands", "",
                f"Last updated: {now:%B} {now.day} {now.year}, {now:%I:%M %p}.".replace(", 0", ", "),
                f"Right now: {_RIGHT_NOW[state]}", "",
                "This folder holds one presentation job. Everything needed to finish it is in here."]
        if self.run["asked"]:
            text.append(f"You asked for: {', '.join(map(_plain, self.run['asked']))}.")
        text += ["", "## What is done", ""]
        text += [f"- {_plain(lane).capitalize()}: {s.count('done')} of {len(s)} pieces." for lane, s in states.items()]
        text += [] if states else ["Nothing yet."]
        if named["asking"]:
            text += ["", "## Waiting for your answer", ""] + [f"- {name}" for name in named["asking"]]
        text += ["", "## The next step", "", _NEXT_STEP[state]]
        if state.startswith("working"):
            if named["started"]:
                text.append(f"Being made now: {len(named['started'])}, starting with {named['started'][0]}.")
            if named["ready"]:
                text.append(f"Next in line: {named['ready'][0]}.")
        return "\n".join(text) + "\n"


def _plain(name: str) -> str:
    """picture/slide-014 becomes "picture for slide 14"."""
    words = name.replace("/", " for ").replace("-", " ").replace("_", " ")
    return re.sub(r"\b0+(?=\d)", "", words)


# --- a finished interview becomes a run --------------------------------------------------------------------------
# The interview driver finishes into working/copy/intake.json plus a complete ledger and a signed
# transcript; it never writes RUN.json. Every door passes through ensure_run_from_interview before
# it starts a runner, so a finished folder is made into a run exactly once, in this one place.

NOT_A_RUN = "that folder is not a run yet. Finish the questions first"
# The ledger says the questions are finished, so these are the true reasons, not NOT_A_RUN.
_UNSIGNED_TRANSCRIPT = ("you finished the questions, but the record of your answers could not be "
                        "signed on this computer, so the build cannot start yet. Set up signing "
                        "on this computer, or update the Presentations department, then start again")
_INCOMPLETE_RECORD = ("you finished the questions, but the record of your answers is not whole, "
                      "so the build cannot start yet. Restart the questions, then start again")

OLD_DECK = "This deck was started by the older slide maker and has to be finished there"

# One deliverable tick -> the lanes that make it. The deck and its plan are always asked for.
_TICK_LANES = {
    "script": ("speech",),
    "voice": ("speech",),
    "video": ("video", "speech"),
    "sales_checkout": ("sales_page", "checkout_page"),
    "vsl_page": ("vsl_page",),
    "workbook": ("workbook",),
    "infographic": ("infographic",),
    "emails": ("emails",),
    "motion": ("motion",),
}
_SIGNATURE_FRAMES = ("rulebook", "vault", "quest", "original")
_MODES = ("ultra", "standard", "saver", "economy")
COST_WAIT_SECONDS = 6.0  # bounded wait for the live price read, as the interview page uses (U45)


def _json_obj(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _finished_interview(root: Path) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """What --complete leaves behind, or NOT_A_RUN. A file existing is never enough: the ledger
    must say complete, the transcript must carry its signature, and the record must be whole."""
    ledger = _json_obj(root / "working" / "interview" / "intake_ledger.json")
    if ledger is None or ledger.get("status") != "complete" or ledger.get("complete") is not True:
        raise FileNotFoundError(NOT_A_RUN)
    transcript = _json_obj(root / "working" / "interview" / "intake_transcript.json")
    if (transcript is None or transcript.get("format") != "sp-intake-transcript-v1"
            or not str(transcript.get("driver_signature") or "").strip()):
        raise FileNotFoundError(_UNSIGNED_TRANSCRIPT)
    intake = _json_obj(root / "working" / "copy" / "intake.json")
    if intake is None:
        raise FileNotFoundError(_INCOMPLETE_RECORD)
    sp_path = root / "working" / "copy" / "sp_intake.json"
    sp = _json_obj(sp_path) if sp_path.is_file() else None
    if sp_path.is_file() and sp is None:
        raise FileNotFoundError(_INCOMPLETE_RECORD)
    if sp is not None:
        answers = sp.get("answers") if isinstance(sp.get("answers"), Mapping) else {}
        if (sp.get("record_committed_atomically") is not True
                or str(sp.get("signature_frame") or "") not in _SIGNATURE_FRAMES
                or any(not str(answers.get("q%d" % i) or "").strip() for i in range(1, 9))):
            raise FileNotFoundError(_INCOMPLETE_RECORD)
    else:
        answers = intake.get("answers") if isinstance(intake.get("answers"), Mapping) else {}
        if intake.get("interview_confirmed") is not True or not answers or not str(intake.get("deck_type") or "").strip():
            raise FileNotFoundError(_INCOMPLETE_RECORD)
    return intake, sp


def _answer_of(intake: Mapping[str, Any], sp: Optional[Mapping[str, Any]], qid: str) -> Any:
    """One answer by its question id, wherever the record keeps it."""
    sources = []
    for doc in (sp, intake):
        if isinstance(doc, Mapping):
            if isinstance(doc.get("answers"), Mapping):
                sources.append(doc["answers"])
            sources.append(doc)
            if isinstance(doc.get("intake"), Mapping):
                sources.append(doc["intake"])
            for section in ("deck_brief", "pre_presentation_capture"):
                if isinstance(doc.get(section), Mapping):
                    sources.append(doc[section])
    for src in sources:
        for key in (qid, qid.upper()):
            value = src.get(key) if isinstance(src, Mapping) else None
            if value not in (None, ""):
                return value
    return None


def _structure_source() -> Optional[Path]:
    for parent in Path(__file__).resolve().parents:
        skill = parent / "51-signature-presentation"
        if (skill / "scripts" / "sacred-structure-hashes.json").is_file():
            path = skill / "structure" / "sp_structure.json"
            return path if path.is_file() else None
    return None


def _cost_answers(intake: Mapping[str, Any], sp: Optional[Mapping[str, Any]], signature: bool,
                  ticks: List[str]) -> Dict[str, Any]:
    """The answers the cost helper sums, in its shape, counting only what was ticked."""
    answers: Dict[str, Any] = {}
    raw = intake.get("answers") if isinstance(intake.get("answers"), Mapping) else {}
    for key, value in raw.items():
        answers[str(key)] = value
    for qid in ("presentation_type", "duration_min", "teaching_steps"):
        if qid not in answers:
            value = _answer_of(intake, sp, qid)
            if value is not None:
                answers[qid] = value
    if signature:
        answers["presentation_type"] = "signature"
    answers["deliverables"] = ", ".join(ticks)
    return answers


def _look_samples_paid(root: Path) -> int:
    """Look pictures already paid for in this folder: one per saved task id (as the page counts)."""
    path = root / "ledger.jsonl"
    if not path.is_file():
        return 0
    seen = set()
    for line in _ledger.read_lines(path):
        if str(line.get("unit") or "").startswith("look_sample/") \
                and line.get("event") in ("submitted", "resent", "found_by_tag") and line.get("task_id"):
            seen.add(str(line["task_id"]))
    return len(seen)


def _cost_file_ok(path: Path) -> bool:
    """True only when the saved guess would actually guard: a guess and a credit rate, both above 0."""
    data = _json_obj(path)
    if data is None:
        return False
    try:
        return float(data.get("guess") or 0.0) > 0 and float(data.get("usd_per_credit") or 0.0) > 0
    except (TypeError, ValueError):
        return False


def _write_cost_fallback(root: Path, helpers: Any, answers: Mapping[str, Any], look_samples: int) -> bool:
    """The guess from the last written-down price (no live read). True when a usable file stands."""
    def no_live_price() -> Any:
        raise RuntimeError("no live price read")

    try:
        answer = helpers.cost_guess(answers, look_samples=look_samples, reader=no_live_price)
        rate = float(helpers._kie().load_price_evidence().get("usd_per_credit") or 0.0)
    except Exception:  # noqa: BLE001 -- no written-down price on this box; leave no file behind
        return False
    if answer.guess <= 0 or rate <= 0:
        return False
    save(root, "plan/cost.json", json.dumps(
        {"guess": round(answer.guess, 4), "usd_per_credit": rate, "line": answer.line},
        indent=2) + "\n")
    return _cost_file_ok(root / "plan" / "cost.json")


def _write_cost_from_interview(root: Path, answers: Mapping[str, Any], look_samples: int) -> None:
    """plan/cost.json from the interview page's own helper, before RUN.json is made.

    A slow or unreadable live price read never holds the start: after a short wait the guess
    falls back to the last written-down price and its date, with no live read at all. When even
    that cannot be read, no file is left behind: a guess of 0 or a credit rate of 0 would turn
    the money guard off in silence, where no file at all brings the runner's plain warning and
    its built-in guess (money.BUILT_IN_GUESS).
    """
    target = root / "plan" / "cost.json"
    if target.is_file():
        if _cost_file_ok(target):
            return
        target.unlink()  # left by an earlier try that could not read a price; make it again
    helpers = None
    try:
        from . import interview_helpers as helpers_module

        helpers = helpers_module
    except Exception:  # noqa: BLE001 -- a missing helper leaves no file; the runner warns in plain words
        helpers = None
    if helpers is not None:
        done: Dict[str, Any] = {}

        def work() -> None:
            try:
                done["answer"] = helpers.save_cost(root, answers, look_samples=look_samples)
            except BaseException as exc:  # noqa: BLE001 -- the run still starts
                done["error"] = exc

        thread = threading.Thread(target=work, name="save-cost", daemon=True)
        thread.start()
        thread.join(COST_WAIT_SECONDS)
        if not thread.is_alive() and "error" not in done and _cost_file_ok(target):
            return
        if _write_cost_fallback(root, helpers, answers, look_samples):
            return
    if target.is_file():
        target.unlink()


_INTERVIEW_BRIDGE: Any = None
_BRIDGE_TRIED = False


def _interview_bridge() -> Any:
    """The interview app's bridge, which owns the look table and the people cast words."""
    global _INTERVIEW_BRIDGE, _BRIDGE_TRIED
    if not _BRIDGE_TRIED:
        _BRIDGE_TRIED = True
        path = Path(__file__).resolve().parents[2] / "intake" / "interview-app" / "bridge" / "intake_bridge.py"
        if path.is_file():
            try:
                spec = importlib.util.spec_from_file_location("intake_bridge_for_run_folder", str(path))
                module = importlib.util.module_from_spec(spec)
                sys.modules[spec.name] = module
                try:
                    spec.loader.exec_module(module)
                except BaseException:
                    sys.modules.pop(spec.name, None)
                    raise
                _INTERVIEW_BRIDGE = module
            except Exception:  # noqa: BLE001 -- a missing bridge never stops a start
                _INTERVIEW_BRIDGE = None
    return _INTERVIEW_BRIDGE


def _save_interview_look(root: Path, intake: Mapping[str, Any], sp: Optional[Mapping[str, Any]]) -> None:
    """The look and the people picked in chat: plan/style.json and plan/cast.json for the new builder.

    The interview page's bridge writes plan/style.json before the start; nothing on the chat path
    does. Answers from the finished record use the bridge's own one look table and cast words.
    """
    pick = str(_answer_of(intake, sp, "look") or "").strip().lower()
    people = str(_answer_of(intake, sp, "people_in_pictures") or "").strip()
    if not pick and not people:
        return
    bridge = _interview_bridge()
    if bridge is None:
        return
    plan = root / "plan"
    if pick and not (plan / "style.json").is_file():
        brand = str(_answer_of(intake, sp, "brand_primary") or "")
        picked = next((d for d in bridge._look_definitions(brand) if d["set"] == 1 and d["key"] == pick), None)
        if picked is not None:
            save(root, "plan/style.json", json.dumps({
                "family": picked["style"]["family"], "palette": picked["style"]["palette"],
                "look": pick, "set": 1, "label": picked["label"]}, indent=2) + "\n")
    if people and not (plan / "cast.json").is_file():
        cast = bridge._look_cast({"people_in_pictures": people,
                                  "people_who": _answer_of(intake, sp, "people_who") or ""})
        if cast:
            save(root, "plan/cast.json", json.dumps({"default": cast}, indent=2, ensure_ascii=False) + "\n")


def refuse_old_deck(run_dir: Union[str, Path]) -> None:
    """ValueError when the older slide maker started this folder: a new run would pay for its work twice.

    Same test as the launcher and presentation-canonical-entry.sh. A folder with RUN.json is already ours.
    """
    root = Path(run_dir)
    if (root / "state.json").is_file() and not (root / "RUN.json").is_file():
        raise ValueError(OLD_DECK)

def ensure_run_from_interview(run_dir: Union[str, Path]) -> Path:
    """Make the run from a finished interview when RUN.json is missing; leave an existing run alone.

    Raises FileNotFoundError (NOT_A_RUN words) when the interview is not finished, and ValueError
    in plain words when a ticked deliverable, mode or setting cannot be made into lanes, or when
    the older slide maker started this deck. Two doors
    starting the same folder at once are serialized on one lock file; a crash before RUN.json is
    written leaves the folder exactly as it was, ready to be tried again.
    """
    root = Path(run_dir).resolve()
    if (root / "RUN.json").is_file():
        return root
    if not root.is_dir():
        raise FileNotFoundError(NOT_A_RUN)
    refuse_old_deck(root)
    intake, sp = _finished_interview(root)
    signature = sp is not None or str(_answer_of(intake, sp, "presentation_type") or "") == "signature"

    raw_ticks = _answer_of(intake, sp, "deliverables")
    if raw_ticks is None:
        ticks: List[str] = []
        if sp is None:
            raise FileNotFoundError(NOT_A_RUN)
    elif isinstance(raw_ticks, (list, tuple)):
        ticks = [str(t).strip() for t in raw_ticks if str(t).strip()]
    else:
        ticks = [t.strip() for t in str(raw_ticks).split(",") if t.strip()]
    wanted = {"plan", "deck"}
    for tick in ticks:
        lanes = _TICK_LANES.get(tick)
        if lanes is None:
            raise ValueError("I do not know a build choice called %r. "
                             "Finish the questions again, or untick it, then start again." % tick)
        wanted.update(lanes)
    if signature and raw_ticks is None:
        wanted.add("speech")  # the Signature interview asks for no pieces; its package is deck + speech
    from .unit_api import LANES
    asked = [lane for lane in LANES if lane in wanted]

    mode = _answer_of(intake, sp, "run_mode")
    mode = str(mode).strip() if mode not in (None, "") else None
    if mode is not None and mode.lower() not in _MODES:
        raise ValueError("I do not know a mode called %r. "
                         "The choices are Ultra, Standard and Saver." % mode)
    pick_raw = _answer_of(intake, sp, "pick_for_me")
    pick_for_me: Optional[bool] = None
    if isinstance(pick_raw, bool):
        pick_for_me = pick_raw
    elif pick_raw is not None and str(pick_raw).strip() != "":
        word = str(pick_raw).strip().lower()
        if word in ("yes", "true"):
            pick_for_me = True
        elif word in ("no", "false"):
            pick_for_me = False
        else:
            raise ValueError("I could not read your answer about picking for you. "
                             "Finish the questions again, then start again.")
    title = _answer_of(intake, sp, "title")
    if title in (None, "") and sp is not None:
        title = (sp.get("answers") or {}).get("q1")
    title = str(title).strip() if title not in (None, "") else ""
    picture_word = _answer_of(intake, sp, "picture_model")
    # 02 R21/R61: the picture reader is the writer client's checker pick, chosen at run time from
    # the live list; its role name is recorded here, never a typed model id.
    models = ({"picture_model": str(picture_word).strip(), "picture_reader": "checker"}
              if picture_word not in (None, "") else {})
    session = _json_obj(root / "session.json") or {}
    run_id = ""
    for value in (intake.get("run_id"), session.get("run_id"), intake.get("intake_session_id"),
                  session.get("intake_session_id")):
        if value not in (None, ""):
            run_id = str(value)
            break
    if not run_id:
        run_id = root.name

    pin: Dict[str, Path] = {"intake.json": root / "working" / "copy" / "intake.json"}
    if sp is not None:
        pin["sp_intake.json"] = root / "working" / "copy" / "sp_intake.json"
    if signature:
        structure = _structure_source()
        # shortcut: only the Signature rules are pinned today; add a rule file here when a lane reads one from plan/.
        if structure is None:
            raise ValueError("I could not find the Signature rules for this talk on this computer. "
                             "Update the Presentations department, then start again.")
        pin["sp_structure.json"] = structure

    lock_fd = os.open(root / ".start-run.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        if (root / "RUN.json").is_file():
            return root
        # The cost guess goes in before RUN.json: a crash between the two files then leaves a
        # cost file with no run yet (kept on the retry), never a run with no money guard.
        _write_cost_from_interview(root, _cost_answers(intake, sp, signature, ticks),
                                   _look_samples_paid(root))
        made = True
        try:
            RunFolder.create(root, run=run_id, title=title, asked=asked, mode=mode,
                             models=models, pin=pin, pick_for_me=pick_for_me, deliverables=ticks)
        except FileExistsError:
            made = False  # made by a starter that does not take this lock; RUN.json is written whole or not at all
        if made:
            _save_interview_look(root, intake, sp)
        return root
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)
