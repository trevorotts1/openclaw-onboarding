"""Delivery (U21): every finished lane is checked, handed to the person once, and gets a receipt (R52, R53).

    receipt/<lane> -> delivery/<lane>-receipt.json    one for each lane the person asked for

The run can only be `done` when every unit is done, so it can only be done when every chosen lane has every
unit done and its receipt. One receipt does four things:

1. It checks the lane against its done rule (bundle.verify). The piece that breaks it is made again, twice at
   most. After that the person decides, and the 15 minute timer never does.
2. It sends each file to the person's chat, and to the media library when a token is on the box. U17 already
   put the video there, so its entry is kept and the video is not uploaded again.
3. When chat cannot be reached: on a Mac the files go to Downloads; on any other box each file gets a link.
4. It writes the receipt, then tells the progress page.

A send is written down the moment it lands (delivery/.sent-<lane>.json: which file, its fingerprint, its link), so
a runner that is stopped and started again never sends a file twice. The receipt itself keeps the contract's shape.
Everything that touches the outside is a function under "the outside", so a test can swap each one for a fake.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import bundle  # noqa: E402
from runner.bundle import _json, _sha, _text  # noqa: E402
from runner.decisions import Decisions, note as picked_note  # noqa: E402
from runner.doors.openclaw import ENV_CHANNEL, ENV_TARGET, LANE_WORDS  # noqa: E402
from runner.errors import show_error  # noqa: E402
from runner.ladder import MAX_TRY_AGAIN  # noqa: E402
from runner.ledger import now  # noqa: E402
from runner.run_folder import save  # noqa: E402
from runner.unit_api import LANES, Done, Failed, Unit, UnitFailed  # noqa: E402

AFTER = ("plan/outline",)
AGAIN, AS_IT_IS = "A", "B"
POLL_SECONDS = 0.5
INTENT = "delivery/.send-intent-%s.json"   # the sender child writes this before its call: a restarted runner waits for it
SENDER_WAIT_SECONDS = 660.0                # longer than _chat's own 600 s timeout; then the try starts again
_PAGE_TURN = threading.Lock()   # the last message to the progress page is always the newest one


def units(run_dir, asked):
    """One receipt for each lane asked for. It waits for every unit of its lane, by the lane files' own names."""
    everything, _silent = bundle.all_units(run_dir, asked)
    out = []
    for lane in LANES:
        if lane not in (asked or ()) or lane in ("plan", "bundle"):
            continue
        needs = ["plan/outline"] + [unit.name for unit in everything if unit.lane == lane
                                    or (lane == "video" and unit.name.startswith("voice/"))
                                    or (lane == "vsl_page" and unit.name == "upload/video")]
        out.append(Unit("receipt/" + lane, "bundle", "local", "delivery/%s-receipt.json" % lane,
                        lambda given, lane=lane: deliver(given, lane), needs=needs))
    return out


def deliver(given, lane):
    root = given.run_dir
    if _json(root / given.unit.makes).get("lane") == lane:
        done = Done(given.unit.makes)   # sent already; the runner stopped before it could write that down
    else:
        _all_made(given, lane)
        notes = _check(given, lane) + _notes(root, lane)
        files = _files(root, lane)
        sent, more = _send(given, lane, files)
        done = given.save(json.dumps({
            "lane": lane,
            "files": [{"what": what, "file": file, "bytes": (root / file).stat().st_size} for what, file in files],
            "sent": sent,
            "notes": list(dict.fromkeys(notes + more)) or [
                "Everything here passed its check." if files else "There was nothing to make for this one."],
        }, indent=1, ensure_ascii=False) + "\n")
    _tell_page(given)
    return done


# --- 1. the done rule, and what happens when it is broken ---------------------------------------------------------

def _all_made(given, lane: str) -> None:
    """A lane file that could not list its units yet (a helper is missing) left this receipt nothing to wait for."""
    root = given.run_dir
    everything, silent = bundle.all_units(root, _json(root / "RUN.json").get("asked") or ())
    mine, now_ = [u.name for u in everything if u.lane == lane], _json(root / "units.json").get("units") or {}
    late = [name for name in mine if name not in given.unit.needs]
    if (silent and not mine) or any((now_.get(name) or {}).get("state") != "done" for name in late):
        raise UnitFailed(Failed("I am not done making your %s. If something it needs is missing on this computer, "
                                "set it up. Then I will try again." % LANE_WORDS[lane], detail="; ".join(silent)))


def _check(given, lane: str) -> List[str]:
    """Nothing is sent until the rule holds, or the person says to send it as it is. Gives back notes to keep."""
    root, me, notes = given.run_dir, given.unit.name, []
    before = {unit: _changed_at(path) for unit, path in given.inputs.items()}
    try:
        problems = bundle.in_a_child(given, "bundle", "verify", root, lane)
    except (bundle.ChildFailed, ValueError, IndexError) as exc:
        raise UnitFailed(Failed("I could not check your %s just now. I will try again." % LANE_WORDS[lane],
                                detail=str(exc)))
    for problem in problems:
        unit = problem["unit"]
        words = "One piece of your %s is not right: %s." % (LANE_WORDS[lane], problem["reason"].rstrip("."))
        if unit not in given.unit.needs:
            raise UnitFailed(Failed(words + " I will check it again."))
        if _changed_at(given.inputs[unit]) not in (before[unit], None):
            return _check(given, lane)   # another lane had it made again while we looked: never pay for it twice
        answers = _answers(root, me, unit)
        if answers and answers[-1] == AS_IT_IS:
            notes.append("You said to send this as it is. " + words)
            continue
        if bundle.sent_back(root, me, unit) < MAX_TRY_AGAIN * (1 + answers.count(AGAIN)):
            raise UnitFailed(Failed(words + " I will make it again.", redo=unit))
        _ask(given, me, unit, words, AS_IT_IS if problem.get("fine_as_it_is") else AGAIN)
        return _check(given, lane)
    return notes


def _changed_at(path: Path) -> Optional[int]:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _answers(root: Path, me: str, unit: str) -> List[str]:
    """What the person said so far about this piece, oldest first."""
    out = []
    for raw in _text(root / "decisions.jsonl").splitlines():
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if isinstance(line, dict) and (line.get("id"), line.get("unit"), line.get("state")) == \
                ("unit_fix", me, "answered") and (line.get("blocks") or [""])[-1] == unit:
            out.append(str(line.get("answer")))
    return out


def _ask(given, me: str, unit: str, words: str, recommended: str) -> None:
    # shortcut: this waits inside work, as the picture check and the page install do, because Failed(ask=...)
    # cannot carry these two choices. Return Failed(ask=...) once the runner can carry a lane's own question.
    book = Decisions(given.run_dir)
    if (book.get("unit_fix", me) or {}).get("state") != "open":
        book.open("unit_fix", me, words + " I made it again and it is still not right. What should I do?",
                  [{"key": AGAIN, "label": "Make it again"}, {"key": AS_IT_IS, "label": "Send it as it is"}],
                  recommended, blocks=[me, unit], person_only=True, allow_typed_answer=False)
    while book.get("unit_fix", me)["state"] == "open":
        given.alive()
        time.sleep(POLL_SECONDS)


# --- 2. what the person gets ---------------------------------------------------------------------------------------

def _files(root: Path, lane: str) -> List[Tuple[str, str]]:
    """(what it is, where it is) for each thing handed over. Many small files become one."""
    if lane == "deck":
        return [("PowerPoint", bundle.POWERPOINT), ("PDF of your slides", bundle.PDF)]
    if lane == "speech":
        from runner.lanes import speech as _speech_lane

        files = [("Speech", "delivery/speech.pdf"), ("Presenter guide", "delivery/presenter-guide.pdf"),
                 ("Teleprompter", "delivery/teleprompter.html")]
        # No recording was ticked: there are no voice files to hand over.
        asked = _json(root / "RUN.json").get("asked") or ()
        if _speech_lane._wants_voice(root, asked):
            voices = ["audio/slide-%03d.mp3" % n for n in bundle.slide_numbers(root)]
            files.append(("Voice recording", _zip(root, "delivery/voice-recording.zip", voices)))
        return files
    if lane == "video":
        from runner.lanes import video
        return [("Video", video.JOIN_FILE)]
    if lane in bundle.PAGE_LANES:
        role = bundle.PAGE_LANES[lane]
        ready = _json(root / "pages" / ("%s-install.json" % role)).get("zip")
        return [(LANE_WORDS[lane].capitalize(), ready or _zip(
            root, "delivery/%s-page-files.zip" % role,
            ["pages/%s.html" % role, "renders/page-%s.png" % role], keep_folders=True))]
    if lane == "workbook":
        return [("Workbook", "extras/workbook.pdf"), ("Workbook to type in", "extras/workbook-fillable.pdf")]
    if lane == "infographic":
        return [("Infographic", "extras/infographic.png")]
    from runner.lanes import extras
    if lane == "emails":
        asked = _json(root / "RUN.json").get("asked") or ()
        text = ""
        for item in extras.email_plan(root, asked):
            email = _json(root / "extras" / ("email-%03d.json" % item["number"]))
            text += "Email %d\nSubject: %s\n\n%s\n\n\n" % (item["number"], email.get("subject"), email.get("body"))
        save(root, "delivery/follow-up-emails.txt", text)
        return [("Follow-up emails", "delivery/follow-up-emails.txt")]
    clips = ["extras/motion-slide-%03d.mp4" % n for n in extras.motion_slides(root)]
    return [("Moving graphics", _zip(root, "delivery/moving-graphics.zip", clips))] if clips else []


def _zip(root: Path, target: str, files: List[str], keep_folders: bool = False) -> str:
    part = root / target.replace("delivery/", "delivery/.part-")
    with zipfile.ZipFile(part, "w") as box:
        for file in files:   # a fixed date: the same files always make the same zip, so it is known if sent before
            info = zipfile.ZipInfo(file if keep_folders else Path(file).name)
            info.external_attr = 0o644 << 16   # without this the unpacked files cannot be opened
            box.writestr(info, (root / file).read_bytes())
    os.replace(part, root / target)
    return target


_PAGE_WORDS = {"sales": "sales page", "checkout": "checkout page", "vsl": "video sales letter page"}


def _brief_words(root: Path, brief: Mapping[str, Any], page_lanes: List[str]) -> str:
    """One truthful sentence block about simple and kept Signature pages, said once per run."""
    from runner.lanes.pages import run_made_page  # the one definition, shared with write_page

    simple: List[str] = []
    kept: List[str] = []
    for name in page_lanes:
        role = bundle.PAGE_LANES[name]
        out = root / "pages" / ("%s.html" % role)
        if not out.is_file():
            continue
        (simple if run_made_page(out) else kept).append(_PAGE_WORDS[role])
    if brief.get("status") == "failed":
        words = "I could not get your Signature page brief ready."
        if kept and simple:
            words += " Your finished Signature page (%s) is kept as it is, and the other pages are the simple pages." \
                % ", ".join(kept)
        elif kept:
            words += " Your finished Signature pages (%s) are kept as they are." % ", ".join(kept)
        elif simple:
            words += " These are the simple pages."
        return words
    where = ", ".join(brief.get("written") or []) or "working/skills"
    if kept and simple:
        first = "These are the simple pages, apart from your finished Signature page (%s), which I kept as it is." \
            % ", ".join(kept)
    elif kept:
        first = "These are your finished Signature pages (%s), kept as they are. They are not the simple pages." \
            % ", ".join(kept)
    else:
        first = "These are the simple pages."
    return "%s Your Signature page brief is ready in %s." % (first, where)


def _notes(root: Path, lane: str) -> List[str]:
    """What the person should know: what the timer picked, what a check left out, and where the pages are."""
    everything, _silent = bundle.all_units(root, _json(root / "RUN.json").get("asked") or ())
    lane_units = [unit for unit in everything if unit.lane == lane]
    names, out = {unit.name for unit in lane_units}, []
    for record in Decisions(root).current():
        chosen = next((c["label"] for c in record["choices"] if c["key"] == record["answer"]), "")
        if picked_note(record) and record["unit"] in names and chosen.lower().startswith("use this"):
            slide = re.search(r"/slide-0*(\d+)$", record["unit"])
            out.append("%s was picked for you. Tell me if you want it done again."
                       % ("Slide " + slide.group(1) if slide else "One piece of your " + LANE_WORDS[lane]))
    for unit in lane_units:
        if unit.kind == "check":
            check = _json(root / unit.makes)
            out += [check[key] for key in ("receipt_note", "receipt_line") if check.get(key)]
    if lane in bundle.PAGE_LANES:
        put_in = _json(root / "pages" / ("%s-install.json" % bundle.PAGE_LANES[lane]))
        out += put_in.get("notes") or []
        out.append("Your %s is saved as a draft in Convert and Flow. Your files are here too." % LANE_WORDS[lane]
                   if put_in.get("status") == "draft_installed" else
                   "Your %s is in the files here. It is not in Convert and Flow yet." % LANE_WORDS[lane])
        if "publish/pages" in names:
            out += _json(root / "pages" / "publish.json").get("notes") or []
        brief = _json(root / "pages" / "signature-brief.json")
        if brief.get("status") in ("handed_off", "failed"):
            asked_pages = [name for name in bundle.PAGE_LANES
                           if name in (_json(root / "RUN.json").get("asked") or ())]
            if lane == (asked_pages or [lane])[0]:
                out.append(_brief_words(root, brief, asked_pages or [lane]))
        if lane == "vsl_page" and not _json(root / "delivery" / "video-upload.json").get("ghl_url"):
            out.append("Your video is not on this page yet. Put it on the page before you publish it.")
    return out


# --- 3. handing it over ---------------------------------------------------------------------------------------------

def _send(given, lane: str, files: List[Tuple[str, str]]) -> Tuple[List[Dict[str, str]], List[str]]:
    root, title = given.run_dir, _json(given.run_dir / "RUN.json").get("title") or "Your presentation"
    log, notes, stuck, chat_is_up = "delivery/.sent-%s.json" % lane, [], [], True
    sent = _json(root / log).get("sent") or []

    def once(to: str, file: str, send) -> Dict[str, str]:
        """Send this file to this place, unless it is written down that this very file already went there.

        The sender writes its own line the moment the file lands (see `_remember_sent`), so a send that
        landed while the runner was stopped is in the log already. A send still on its way from a child
        of a runner that died is waited for (see `_wait_for_sender`) and its line is then read back.
        """
        given.alive()
        mark = _sha(root / file)

        def recorded() -> Optional[Dict[str, str]]:
            for item in _json(root / log).get("sent") or []:
                if item not in sent:
                    sent.append(item)
            return next((old for old in sent if (old["to"], old["file"], old["mark"]) == (to, file, mark)), None)

        found = recorded()
        if found is not None:
            return found
        _wait_for_sender(given, root, lane, to, file, mark)
        found = recorded()
        if found is not None:
            return found
        got = send()
        found = recorded()
        if found is None:
            found = {"to": to, "t": now().isoformat(timespec="seconds"), "id": got[0], "file": file,
                     "url": got[1], "mark": mark}
            sent.append(found)
            save(root, log, json.dumps({"sent": sent}, indent=1))
        return found

    library = library_is_connected()
    if lane == "video":   # U17 did this part, once: its entry is kept word for word
        library, upload = False, _json(root / "delivery" / "video-upload.json")
        file = files[0][1]
        for item in upload.get("sent") or []:
            entry = dict(item, file=file, url=upload.get("ghl_url") or "", mark=_sha(root / file))
            sent += [] if entry in sent else [entry]
            notes += upload.get("notes") or []
    for what, file in files:
        path, words = root / file, "%s: %s" % (title, what)
        if library:
            try:
                once("media_library", file, lambda: send_to_library(given, path, words))
            except Exception as exc:  # noqa: BLE001 -- a library that says no never holds the files back
                given.alive()
                show_error("media_library_failed", "%s: %s" % (file, str(exc)[:500]), root, place="delivery")
                notes.append("I could not put this in your media library: %s." % what)
        if chat_is_up:
            try:
                once("chat", file, lambda: (send_to_chat(given, path, words), ""))
                continue
            except Exception as exc:  # noqa: BLE001 -- chat is down for now; every file still gets to the person
                given.alive()
                chat_is_up = False
                show_error("chat_unreachable", str(exc)[:500], root, place="delivery",
                           variant=None if this_is_a_mac() else "server")
        if this_is_a_mac():
            folder = "%s (%s)" % (re.sub(r"[^\w '-]+", " ", title).strip() or "Your presentation",
                                  _json(root / "RUN.json").get("run"))
            try:
                once("downloads", file, lambda: (_copy(path, downloads_folder() / folder / path.name), ""))
                notes.append("I could not send to your chat. Your files are in your Downloads folder, in the folder "
                             "named %s." % folder)
                continue
            except OSError as exc:   # a full disk, or a folder this program may not open
                show_error("unexpected", "Downloads: %s" % str(exc)[:500], root, place="delivery")
        link = next((s["url"] for s in sent if s["file"] == file and s["url"]), "") or link_to(root, file)
        if link:
            once("link", file, lambda: (link, link))
            notes.append("I could not send to your chat. Your progress page has a link for each file.")
        else:
            stuck.append(what)
    if stuck:
        raise UnitFailed(Failed("I could not reach your chat, and I have no other way yet to give you: %s. Your "
                                "files are safe here. I will try again." % ", ".join(stuck)))
    return [{key: item[key] for key in ("to", "t", "id")} for item in sent
            if item["mark"] == _sha(root / item["file"])], notes


def _pid_alive(pid: Any) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _wait_for_sender(given, root: Path, lane: str, to: str, file: str, mark: str) -> None:
    """A runner that died hard left a send child of its own running (start_new_session): wait for it."""
    intent = _json(root / (INTENT % lane))
    if (intent.get("to"), intent.get("file"), intent.get("mark")) != (to, file, mark):
        return
    pid = intent.get("pid")
    if not _pid_alive(pid):
        try:
            (root / (INTENT % lane)).unlink(missing_ok=True)   # the child died before it sent anything
        except OSError:
            pass
        return
    end = time.monotonic() + SENDER_WAIT_SECONDS
    while _pid_alive(pid):
        if time.monotonic() >= end:
            raise UnitFailed(Failed("I am still handing your files over. I will try again."))
        given.alive()
        time.sleep(POLL_SECONDS)


def _copy(source: Path, target: Path) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(str(source), str(target))
    return "%s/%s" % (target.parent.name, target.name)


# --- 4. the progress page --------------------------------------------------------------------------------------------

def page_view(root: Path) -> Dict[str, Any]:
    """What the progress page shows now: the same numbers as every door, each finished file, and where it is."""
    run, all_units = _json(root / "RUN.json"), _json(root / "units.json").get("units") or {}
    files, places, lanes_in = [], set(), set()
    for path in sorted((root / "delivery").glob("*-receipt.json")):
        receipt = _json(path)
        lanes_in.add(receipt["lane"])
        places |= {item["to"] for item in receipt["sent"]}
        log = _json(root / "delivery" / (".sent-%s.json" % receipt["lane"])).get("sent") or []
        for item in receipt["files"]:
            url = next((s["url"] for s in reversed(log) if s["file"] == item["file"] and s["url"]), None)
            files.append({"what": item["what"], **({"url": url} if url else {})})
    view = {"run": run.get("run"), "title": run.get("title"), "state": run.get("state"), "files": files,
            "units": {name: {"state": unit["state"]} for name, unit in all_units.items()}}
    waiting_for = {name.split("/")[1] for name in all_units if name.startswith("receipt/")} - lanes_in
    if not waiting_for and all(u["state"] == "done" for u in all_units.values() if u["lane"] != "bundle"):
        view["state"] = "done"   # this is the last receipt, and it is on disk
    if places & {"downloads", "link"}:
        view["error"] = {"code": "chat_unreachable", **({"variant": "server"} if "link" in places else {})}
    return view


def _tell_page(given) -> None:
    with _PAGE_TURN:
        try:
            send_to_page(given, page_view(given.run_dir))
        except Exception as exc:  # noqa: BLE001 -- the files are with the person; the page can never undo that
            show_error("unexpected", "progress page: %s" % str(exc)[:500], given.run_dir, place="delivery")


# --- the outside: a test swaps these ---------------------------------------------------------------------------------

def _lane_of(given: Any) -> str:
    name = str(getattr(getattr(given, "unit", None), "name", "") or "")
    return name.split("/", 1)[1] if name.startswith("receipt/") else ""


def _write_intent(run_dir: Any, lane: str, to: str, file: Any) -> None:
    """Written by the sender child before its call, so a runner started after a hard stop can wait for it."""
    root = Path(run_dir).resolve()
    try:
        rel = Path(file).resolve().relative_to(root).as_posix()
        mark = _sha(root / rel)
    except (OSError, ValueError):
        return
    try:
        save(root, INTENT % lane, json.dumps({"lane": lane, "to": to, "file": rel, "mark": mark, "pid": os.getpid()}))
    except OSError:
        pass


def _clear_intent(run_dir: Any, lane: str) -> None:
    try:
        (Path(run_dir).resolve() / (INTENT % lane)).unlink(missing_ok=True)
    except OSError:
        pass


def _remember_sent(run_dir: Any, lane: str, to: str, file: str, id_: str, url: str) -> None:
    """Write one send down the moment it lands, in the process that made it: a stop cannot lose it."""
    root = Path(run_dir).resolve()
    log = "delivery/.sent-%s.json" % lane
    try:
        rel = Path(file).resolve().relative_to(root).as_posix()
        mark = _sha(root / rel)
    except (OSError, ValueError):
        return
    sent = _json(root / log).get("sent") or []
    if any((old.get("to"), old.get("file"), old.get("mark")) == (to, rel, mark) for old in sent):
        return
    sent.append({"to": to, "t": now().isoformat(timespec="seconds"), "id": id_, "file": rel, "url": url,
                 "mark": mark})
    save(root, log, json.dumps({"sent": sent}, indent=1))


def send_to_chat(given, path: Path, words: str) -> str:
    """One file to the person's own chat, through the department's gateway sender. Gives back the message id."""
    target = os.environ.get(ENV_TARGET, "").strip()
    if not target:
        raise RuntimeError("no chat is set up for this run")   # never anyone else's chat instead
    return bundle.in_a_child(given, "deliver", "_chat", given.run_dir, _lane_of(given), target, words, path)


def _chat(run_dir: str, lane: str, target: str, words: str, path: str) -> str:
    """Runs in a child: presentation-notify.py reads its settings from the environment and prints the message id.

    A stop does not cut a file on its way to chat: this process finishes the send, writes the sent line
    and only then exits. Nothing new is started after the stop.
    """
    import contextlib
    import importlib.util
    import io
    import signal
    old_term = signal.signal(signal.SIGTERM, lambda *_: None)
    if lane:
        _write_intent(run_dir, lane, "chat", path)
    try:
        spec = importlib.util.spec_from_file_location("presentation_notify", SCRIPTS / "presentation-notify.py")
        notify = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(notify)
        os.environ.setdefault("PRESENTATION_NOTIFY_TIMEOUT_S", "600")   # its own 30 seconds is meant for words only
        if os.environ.get(ENV_CHANNEL):
            os.environ["PRESENTATION_NOTIFY_CHANNEL"] = os.environ[ENV_CHANNEL]
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            code = notify._send_via_gateway(target, words, [path])
        if code != 0:
            sys.exit(code)
        found = re.search(r"message_id=(\S+)", said.getvalue())
        message_id = found.group(1) if found and found.group(1) != "n/a" else ""
        if lane:
            _remember_sent(run_dir, lane, "chat", path, message_id, "")
        return message_id
    finally:
        if lane:
            _clear_intent(run_dir, lane)
        signal.signal(signal.SIGTERM, old_term)


def library_is_connected() -> bool:
    from runner.lanes import video
    return video._media_connected()


def send_to_library(given, path: Path, words: str) -> Tuple[str, str]:
    """One file to the person's own media library. Gives back (file id, link)."""
    return tuple(bundle.in_a_child(given, "deliver", "_upload", given.run_dir, path, words + path.suffix,
                                   _lane_of(given)))


def _upload(run_dir: str, path: str, name: str, lane: str = "") -> List[str]:
    import ghl_media
    import signal
    old_term = signal.signal(signal.SIGTERM, lambda *_: None)
    if lane:
        _write_intent(run_dir, lane, "media_library", path)
    try:
        made = ghl_media.upload_media(path, ghl_media.resolve_location_id(), name, ghl_media.resolve_location_pit(),
                                      require_png=False, run_dir=run_dir)
        if lane:
            _remember_sent(run_dir, lane, "media_library", path, str(made.get("fileId") or ""),
                           str(made.get("url") or ""))
        return [made["fileId"], made["url"]]
    finally:
        if lane:
            _clear_intent(run_dir, lane)
        signal.signal(signal.SIGTERM, old_term)


def this_is_a_mac() -> bool:
    return sys.platform == "darwin"


def downloads_folder() -> Path:
    return Path.home() / "Downloads"


def link_to(root: Path, file: str) -> str:
    """The Command Center's own file link for this run, when the person can open it from somewhere else."""
    import cc_board
    board = cc_board.board_config()
    task = _json(root / "working" / "checkpoints" / "process_manifest.json").get("cc_task_id")
    if not board or not task or urlsplit(board["base_url"]).hostname in (None, "localhost", "127.0.0.1", "::1"):
        return ""
    return "%s/api/presentations/%s/stage-timings?file=%s" % (board["base_url"], quote(str(task), safe=""),
                                                              quote(file))


def send_to_page(given, view: Dict[str, Any]) -> None:
    save(given.run_dir, "delivery/.page.json", json.dumps(view))
    bundle.in_a_child(given, "deliver", "_page", given.run_dir)


def _page(run_dir: str) -> str:
    """Runs in a child: post the view to this run's own interview link, which is the progress page after Submit."""
    root, key = Path(run_dir), os.environ.get("INTAKE_ADMIN_TOKEN", "")
    sys.path.insert(0, str(SCRIPTS.parent / "intake" / "interview-app" / "bridge"))
    import intake_bridge
    session = _json(root / "working" / "copy" / "intake.json").get("intake_session_id") \
        or _json(root / "plan" / "intake.json").get("intake_session_id")
    home = intake_bridge._interview_dir_for_run(root, session) if key and session else None
    record = intake_bridge._read_session_record_at(home) if home else {}
    if not record.get("token") or "/s/" not in str(record.get("capability_url") or ""):
        return "this run has no progress page"
    status, _answer = intake_bridge._http("POST", record["capability_url"].split("/s/")[0] + "/api/progress",
                                          token=key, body={"token": record["token"],
                                                           **_json(root / "delivery" / ".page.json")})
    if status != 200:
        raise RuntimeError("the progress page answered %s" % status)
    return "posted"
