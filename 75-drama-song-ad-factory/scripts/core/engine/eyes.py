"""eyes.py - the looks at pictures and clips: one vision model, four questions, as items land.

The look is the check item the planner writes beside each picture and clip ("check-clip-01",
kind "check", checks "clip-01"). It turns `ready` when its item lands (ledger.py). Each beat this
part starts one look per ready check on a thread of its own, so looks run side by side and start
before the last item lands; a pass lands the check, and ledger.py walks the check and its item on
to done. A check is a look, not a wall (R-QC-3).

R-QC-1  Each picture and clip is looked at once, as it lands, by a vision model that did not
        write its prompt: right people, right place, anything broken (extra fingers, melted
        faces, garbled words), and for clips with singing or talking the mouth check (R-LIP-2).
R-QC-2  People, place or broken -> the item goes down the ladder: check_failed -> retry with the
        failure note in `error`. A mouth line -> one OmniHuman repair item per failed line
        (kind "repair", waits_for the clip); the piece is remade only under R-LIP-4 (lipsync.py).
R-QC-3  The old measured gates (word budget, hook count, spoken share) become operator notes on
        the item (`operator_notes`); they never stop a run.
R-QC-4  Pictures: the picture itself, one call. Clips: FFmpeg pulls one frame for each second of
        the clip, 512 pixels wide, 45 frames at most, sent in calls of 15. Mouth lines: 6 frames
        for each second of the line plus 3 frames from the half second after it, two yes-or-no
        questions, one "no" fails the line. No vision model on the computer: the looks are
        skipped, plain code checks each file (right length, right size, not black, not silent),
        the ledger marks the run `eyes: none`, and the run still finishes. Cost the road reports
        is counted on the check item.

What the order and the items carry:
    order["vision"]   {"url": "...", "model": "<id>", "key_env": "..."} or
                      {"url": "...", "key_env": "...", "models": [catalog entries]}
                      optional: "modalities", "max_frames" (start 15). Missing or None means
                      this computer has no vision model.
    order["writer_model"]   who wrote the prompts; a prompt item's own `model` wins.
    clip item: "lines": [{"name": "person 1", "start_s": 0.0, "end_s": 2.0}, ...] for the mouths;
               "length_s" (or "duration_s") and "size_bytes" when the expected values are known.
    words item: "sections": [{"delivery": "sung"|"spoken"|"rap", "lines": [...], "tag": ""}],
                "hook" (a line, or its lines), "style", "length_s".

Vision model picks (U16 step 1), and what was read: no vision model's own page was opened in
this build, so image count per call, price and speed stay UNDETERMINED until U11/U16 step 1 read
the page on each road:
    OpenClaw, OpenRouter   openrouter/xiaomi/mimo-v2.6-pro (the build model in ai_models.json
                           whose entry lists "vision", line 26)  https://openrouter.ai/xiaomi/mimo-v2.6-pro
    OpenClaw, Ollama       ollama/minimax-m3 (ai_models.json entry lists "vision"); only when
                           the build model wrote the prompt
    claude-nine, 9Router   the same openrouter/... name through http://127.0.0.1:20128/v1;
                           whether the router passes images is UNDETERMINED (U42)
    DeepSeek Direct        no vision entry in ai_models.json; eyes: none
    session road           not a direct vision road; eyes: none
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import urllib.request
from array import array
from pathlib import Path

FRAME_WIDTH = 512                 # pixels wide; less is never needed to judge a frame
CLIP_FPS = 1                      # one frame for each second of a clip
MAX_CLIP_FRAMES = 45              # 45 frames at most
FRAMES_PER_CALL = 15              # a call carries 15 frames unless the model entry says fewer
MOUTH_FPS = 6                     # 6 frames for each second of a line ...
MOUTH_AFTER_FRAMES = 3            # ... plus 3 frames from the half second after it
LOOK_AGAIN_S = (10, 20, 40, 60)   # after the road gave no answer; the last gap again and again
UNREADABLE_TRIES = 3              # an answer that cannot be read, this many times, fails the look
TOOL_TIMEOUT_S = 300              # FFmpeg and ffprobe on one file
ASK_TIMEOUT_S = 180               # one eyes call
BLACK_MAX = 24                    # a grey frame whose brightest pixel is this dark is black
SILENT_PEAK = 100                 # a 16-bit sample quieter than this is silence
LOOKED = ("picture", "clip")      # the kinds of item the eyes look at
FFMPEG = [os.environ.get("DS_FFMPEG", "ffmpeg")]
FFPROBE = [os.environ.get("DS_FFPROBE", "ffprobe")]

SYSTEM = ("You are the eyes of a video studio. You look at pictures and at frames pulled from "
          "video clips. Answer the questions you are asked in the exact JSON shape named, with "
          "no other words.")
LOOK_PROMPT = (
    "LOOK: %s (%s).\n"
    "%s\n"
    "Answer three yes-or-no questions about what you see, as one JSON object:\n"
    '{"people": "yes" or "no", "place": "yes" or "no", "broken": "yes" or "no"}\n'
    "people: are the right people in it? place: is it the right place? "
    "broken: is anything broken (extra fingers, melted faces, garbled words)?")
MOUTH_PROMPT = (
    "MOUTH: %s line %d.\n"
    "These are %d frames: 6 for each second of the line from %.2f s to %.2f s, and 3 from the "
    "half second after it.\n"
    "Answer two yes-or-no questions about the mouth of %s, as one JSON object:\n"
    '{"moving": "yes" or "no", "still": "yes" or "no"}\n'
    "moving: Is the mouth of %s moving through these frames? "
    "still: Is it mostly still in the last three?")


class _Again(Exception):
    """The road gave no answer, or an answer that could not be read."""

    def __init__(self, why, unreadable=False):
        super().__init__(why)
        self.unreadable = unreadable


REDIRECT_SENTENCE = (
    "The vision model's address tried to send this call on to another address, so I stopped before "
    "your private key could go there; check the vision address in this computer's settings."
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A followed redirect would carry the key to another address."""

    def redirect_request(self, *args, **kwargs):
        return None


# ── which model sees ────────────────────────────────────────────────────────

def catalog(path=None):
    """ai_models.json, this skill's own model list."""
    here = Path(path) if path else (
        Path(__file__).resolve().parents[1] / "choice_card" / "intake_card" / "ai_models.json")
    return json.loads(here.read_text(encoding="utf-8"))


def pick(models=None, writer=None):
    """The vision model for this run: the build model whose entry lists "vision" when it can
    see and did not write the prompt, else the first vision entry that did not write it.
    None when the computer has no usable vision model."""
    book = {}
    if models is None:
        book = catalog()
        models = book.get("models") or ()
    seeing = [m for m in models or ()
              if "vision" in (m.get("modalities") or ()) and m.get("id") != writer]
    if not seeing:
        return None
    build = (book.get("recommended") or {}).get("build")
    return next((m for m in seeing if m.get("id") == build), seeing[0])


def _vision(run, writer=None):
    """The road and model the eyes use for this run, or None when there is no usable one."""
    spec = run.order.get("vision")
    if not spec:
        return None
    out = dict(spec)
    models = out.pop("models", None)
    if models:
        entry = pick(models, writer=writer)
        if not entry:
            return None
        out["model"] = entry.get("id")
        for key in ("url", "key_env", "max_frames"):
            if entry.get(key) is not None:
                out[key] = entry[key]
    if "modalities" in out and "vision" not in (out.get("modalities") or ()):
        return None
    if writer and out.get("model") == writer:
        return None
    if not out.get("model") or not out.get("url"):
        return None
    return out


def _writer(run, target):
    """The model that wrote this item's prompt, when the ledger knows it."""
    for name in target.get("waits_for") or ():
        item = run.items.get(name)
        if item is not None and str(name).startswith("prompt-"):
            model = item.get("model") or item.get("writer_model") or item.get("wrote_by")
            if model:
                return model
    return target.get("wrote_by") or run.order.get("writer_model")


# ── frames (FFmpeg) ─────────────────────────────────────────────────────────

def pull_frames(path, out_dir, *, fps=CLIP_FPS, most=MAX_CLIP_FRAMES, start=None, seconds=None):
    """FFmpeg pulls the frames for one look into `out_dir`, and gives back their paths."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("frame-*.png"):
        old.unlink()
    cmd = list(FFMPEG) + ["-y", "-hide_banner", "-loglevel", "error"]
    if start is not None:
        cmd += ["-ss", "%g" % start]
    if seconds is not None:
        cmd += ["-t", "%g" % seconds]
    cmd += ["-i", str(path), "-vf", "fps=%g,scale=%d:-2" % (fps, FRAME_WIDTH),
            "-frames:v", str(most), str(out / "frame-%04d.png")]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=TOOL_TIMEOUT_S)
    except OSError as why:
        raise RuntimeError("FFmpeg could not be started: %s" % why) from why
    frames = sorted(out.glob("frame-*.png"))
    if done.returncode != 0 or not frames:
        detail = (done.stderr or b"").decode("utf-8", "replace").strip()[:200]
        raise RuntimeError("FFmpeg pulled no frames (%s)" % (
            detail or "exit %s" % done.returncode))
    return frames


def mouth_plan(line):
    """When and how many frames one mouth line sends: 6 a second for the line, plus 3 frames
    from the half second after it (R-LIP-2)."""
    start = float(line.get("start_s", line.get("start", 0.0)))
    end = float(line.get("end_s", line.get("end", start)))
    during = max(0.0, end - start)
    main = max(1, int(round(MOUTH_FPS * during)))
    frames = main + MOUTH_AFTER_FRAMES
    return {"start_s": round(start, 6), "end_s": round(end, 6), "frames": frames,
            "window_s": round(frames / float(MOUTH_FPS), 6)}


def _chunks(rows, size):
    return [rows[n:n + size] for n in range(0, len(rows), max(1, size))]


def _data_url(path, mime="image/png"):
    data = Path(path).read_bytes()
    return "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))


def _path(run, item):
    file = item.get("file")
    if not file:
        return None
    path = Path(file)
    return path if path.is_absolute() else Path(run.folder) / path


# ── one vision call and its answer ──────────────────────────────────────────

def _cost(answer):
    """What the road says one call cost in the run's money, or None when it says nothing."""
    if not isinstance(answer, dict):
        return None
    for holder in (answer.get("usage"), answer):
        if isinstance(holder, dict):
            value = holder.get("cost")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
    return None


def _add(cost, paid):
    return paid if cost is None else cost + (paid or 0.0)


def _ask(cfg, prompt, images):
    """One eyes call: the frames and the question in, (the words, cost or None) out."""
    body = {"model": cfg["model"], "messages": [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": [{"type": "text", "text": prompt}] + [
            {"type": "image_url", "image_url": {"url": url}} for url in images]}]}
    request = urllib.request.Request(
        cfg["url"].rstrip("/") + "/chat/completions", json.dumps(body).encode("utf-8"),
        {"Content-Type": "application/json"})
    key = os.environ.get(cfg["key_env"]) if cfg.get("key_env") else None
    if key:
        request.add_header("Authorization", "Bearer " + key)
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=ASK_TIMEOUT_S) as got:
            answer = json.loads(got.read().decode("utf-8"))
        content = answer["choices"][0]["message"]["content"]
    except Exception as why:                       # noqa: BLE001 - tried again with a gap
        if isinstance(why, urllib.error.HTTPError) and 300 <= why.code < 400:
            raise _Again(REDIRECT_SENTENCE) from None
        raise _Again("the eyes road did not answer: %s: %s" % (type(why).__name__, why)) from why
    return content, _cost(answer)


def _yes(value):
    if isinstance(value, bool):
        return value
    if value in (0, 1):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("yes", "y", "true", "1"):
        return True
    if text in ("no", "n", "false", "0"):
        return False
    return None


def _json_answer(content):
    text = str(content or "").strip()
    bare = text.replace("```json", "").replace("```", "").strip()
    for candidate in [bare] + re.findall(r"\{.*?\}", bare, re.S):
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _verdict_look(content):
    """The four questions' first three: right people, right place, nothing broken."""
    data = _json_answer(content)
    if not isinstance(data, dict):
        return None
    answers = {}
    for key in ("people", "place", "broken"):
        value = _yes(data.get(key))
        if value is None:
            return None
        answers[key] = value
    failed = []
    if not answers["people"]:
        failed.append("people")
    if not answers["place"]:
        failed.append("place")
    if answers["broken"]:
        failed.append("broken")
    return {"pass": not failed, "failed": failed, "answers": answers}


def _verdict_mouth(content):
    """Two yeses pass a mouth line; one "no" fails it."""
    data = _json_answer(content)
    if not isinstance(data, dict):
        return None
    answers = {}
    for key in ("moving", "still"):
        value = _yes(data.get(key))
        if value is None:
            return None
        answers[key] = value
    return {"pass": answers["moving"] and answers["still"], "answers": answers}


# ── plain code checks when there is no vision model (R-QC-4) ────────────────

def _probe(path):
    cmd = list(FFPROBE) + ["-v", "error", "-print_format", "json", "-show_format",
                           "-show_streams", str(path)]
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=TOOL_TIMEOUT_S)
    if done.returncode != 0:
        raise ValueError("ffprobe could not read the file: %s" % (done.stderr or "").strip()[:200])
    info = json.loads(done.stdout or "{}")
    streams = info.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    try:
        duration = float((info.get("format") or {}).get("duration"))
    except (TypeError, ValueError):
        duration = 0.0
    return {"duration": duration, "width": int(video.get("width") or 0),
            "height": int(video.get("height") or 0), "audio": audio is not None}


def _not_black(path, still=False):
    vf = "scale=32:18" if still else "fps=1,scale=32:18"
    cmd = list(FFMPEG) + ["-v", "error", "-i", str(path), "-vf", vf, "-frames:v",
                          str(MAX_CLIP_FRAMES), "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    done = subprocess.run(cmd, capture_output=True, timeout=TOOL_TIMEOUT_S)
    if done.returncode != 0:
        detail = (done.stderr or b"").decode("utf-8", "replace").strip()[:200]
        raise ValueError("ffmpeg could not read the picture: %s" % detail)
    return bool(done.stdout) and max(done.stdout) > BLACK_MAX


def _not_silent(path):
    cmd = list(FFMPEG) + ["-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "8000",
                          "-f", "s16le", "-"]
    done = subprocess.run(cmd, capture_output=True, timeout=TOOL_TIMEOUT_S)
    if done.returncode != 0:
        detail = (done.stderr or b"").decode("utf-8", "replace").strip()[:200]
        raise ValueError("ffmpeg could not read the sound: %s" % detail)
    data = done.stdout[:len(done.stdout) // 2 * 2]
    if not data:
        return False
    samples = array("h")
    samples.frombytes(data)
    return max(max(samples), -min(samples)) >= SILENT_PEAK


def code_look(target, path):
    """R-QC-4: with no vision model on the computer, plain code checks each file: right length,
    right size, not black, not silent."""
    if path is None or not Path(path).is_file():
        return {"pass": False, "failed": ["broken"], "why": "the file is not here"}
    kind = target["kind"]
    failed, measured = [], {}
    try:
        size = Path(path).stat().st_size
    except OSError as why:
        return {"pass": False, "failed": ["broken"], "why": "cannot read the file: %r" % (why,)}
    measured["bytes"] = size
    want_bytes = target.get("size_bytes", target.get("bytes"))
    if size <= 0 or (want_bytes is not None and size != int(want_bytes)):
        failed.append("size")
    try:
        info = _probe(path)
    except FileNotFoundError:
        info = None
        measured["probe"] = "ffprobe is not installed"
    except Exception as why:                       # noqa: BLE001 - an unreadable file is broken
        return {"pass": False, "failed": ["broken"], "why": str(why), "measured": measured}
    if info is not None:
        measured.update(info)
        if kind in ("picture", "clip") and (info["width"] <= 0 or info["height"] <= 0):
            failed.append("size")
        if kind in ("clip", "sound"):
            want = target.get("length_s", target.get("duration_s"))
            wrong = info["duration"] <= 0 or (
                want is not None
                and abs(info["duration"] - float(want)) > max(0.5, 0.05 * float(want)))
            if wrong:
                failed.append("length")
        if kind in ("picture", "clip"):
            try:
                if not _not_black(path, still=kind == "picture"):
                    failed.append("black")
            except FileNotFoundError:
                measured["black"] = "ffmpeg is not installed"
            except Exception as why:               # noqa: BLE001 - an unreadable file is broken
                return {"pass": False, "failed": ["broken"], "why": str(why), "measured": measured}
        if kind in ("clip", "sound"):
            if not info["audio"]:
                failed.append("silent")
            else:
                try:
                    if not _not_silent(path):
                        failed.append("silent")
                except FileNotFoundError:
                    measured["sound"] = "ffmpeg is not installed"
                except Exception as why:           # noqa: BLE001 - an unreadable file is broken
                    return {"pass": False, "failed": ["broken"], "why": str(why),
                            "measured": measured}
    return {"pass": not failed, "failed": failed, "measured": measured}


# ── the old measured gates become operator notes (R-QC-3) ───────────────────

def _gate_tools():
    """The skill's existing gate tools (words_fit, sung_hook, spoken_share), or None."""
    try:
        import words_fit
        import sung_hook
        import spoken_share
        return words_fit, sung_hook, spoken_share
    except ImportError:
        pass
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    try:
        import words_fit
        import sung_hook
        import spoken_share
        return words_fit, sung_hook, spoken_share
    except Exception:                              # noqa: BLE001 - gates off, notes say so
        return None


def legacy_gates(item, order=None):
    """What the old measured gates say about one words item, as plain notes for the operator.
    R-QC-3: a check is a look, not a wall; these notes never fail an item and never stop a run."""
    order = order or {}
    sections = item.get("sections") or []
    if not sections:
        return []
    length_s = item.get("length_s") or order.get("length_s")
    style = item.get("style") or order.get("style")
    tools = _gate_tools()
    if tools is None:
        return [{"gate": "old_gates", "verdict": "unavailable",
                 "note": "the old gate tools are not beside this copy"}]
    words_fit, sung_hook, spoken_share = tools
    notes, counts = [], {"sung": 0, "spoken": 0, "rap": 0}
    for section in sections:
        delivery = section.get("delivery")
        words = sum(len(str(line).split()) for line in section.get("lines") or [])
        if delivery in counts:
            counts[delivery] += words
    if length_s:
        fit = words_fit.preflight(float(length_s), counts["sung"], counts["spoken"],
                                  counts["rap"], style=style)
        if fit.get("outcome") != "ok":
            notes.append({"gate": "word_budget", "verdict": fit.get("reason_code"),
                          "note": fit.get("detail") or ""})
    budget = spoken_share.check_spoken_word_budget(sections)
    if budget.get("verdict") != spoken_share.VERDICT_PASS:
        notes.append({"gate": "spoken_share", "verdict": budget.get("verdict"),
                      "note": "; ".join(budget.get("reasons") or budget.get("flags") or [])})
    hook = item.get("hook")
    if hook and length_s:
        hook_lines = [hook] if isinstance(hook, str) else list(hook)
        sheet = [{"tag": section.get("tag") or "", "delivery": section.get("delivery"),
                  "lines": list(section.get("lines") or [])} for section in sections]
        errs = sung_hook.check_sheet_count(sheet, hook_lines, float(length_s))
        if errs:
            notes.append({"gate": "hook_count", "verdict": "off", "note": "; ".join(errs)})
    return notes


# ── the part the engine calls ───────────────────────────────────────────────

class Eyes:
    def __init__(self):
        self.busy, self.lock, self.marked = set(), threading.Lock(), {}

    def work(self, run):
        """One turn: promote a check whose item landed again, start every ready look, and write
        the old measured gates as notes. True while a look is on its way."""
        here, started = str(run.folder), False
        self._notes(run)
        for name, item in list(run.items.items()):
            target = run.items.get(item.get("checks"))
            if (item["kind"] == "check" and item["status"] == "retry" and target is not None
                    and target["kind"] in LOOKED and target["status"] == "landed"
                    and run.can_start(item)):
                run.move(name, "ready")
        now = run.clock()
        for name, item in list(run.items.items()):
            if item["kind"] != "check" or item["status"] != "ready":
                continue
            target = run.items.get(item.get("checks"))
            if target is None or target["kind"] not in LOOKED:
                continue
            if (item.get("look_again_at") or 0) > now:
                continue
            key = (here, name)
            with self.lock:
                if key in self.busy:
                    continue
                self.busy.add(key)
            self._start(run, key, name, target["id"])
            started = True
        with self.lock:
            going = any(key[0] == here for key in self.busy)
        return going or started

    def _notes(self, run):
        """R-QC-3: measure the old gates once per words item and keep them as notes."""
        for name, item in list(run.items.items()):
            if item.get("operator_notes_checked") or not item.get("sections"):
                continue
            if item.get("status") not in ("landed", "checked", "done"):
                continue
            try:
                fresh = legacy_gates(item, run.order)
            except Exception as why:               # noqa: BLE001 - a gate never stops a run
                fresh = [{"gate": "old_gates", "verdict": "error",
                          "note": "could not measure: %r" % (why,)}]
            before = list(item.get("operator_notes") or ())
            seen = {(note.get("gate"), note.get("note")) for note in before}
            added = [note for note in fresh if (note["gate"], note["note"]) not in seen]
            run.note(name, operator_notes=before + added, operator_notes_checked=True)

    def _start(self, run, key, check_id, target_id):
        def carry():
            try:
                self._look(run, check_id, target_id)
            except Exception as why:               # noqa: BLE001 - one bad look never stops the rest
                print("eyes: %s: %r" % (check_id, why), file=sys.stderr)
            finally:
                with self.lock:
                    self.busy.discard(key)

        try:
            threading.Thread(target=carry, name="eyes-look", daemon=True).start()
        except RuntimeError:                       # no room for one more thread: not started
            with self.lock:
                self.busy.discard(key)
            raise

    def _mark(self, run, value, why=None):
        key = str(run.folder)
        if self.marked.get(key) == value:
            return
        self.marked[key] = value
        facts = {"eyes": value}
        if why:
            facts["why"] = why
        run.log("eyes", **facts)

    def _look(self, run, check_id, target_id):
        check, target = run.items[check_id], run.items[target_id]
        path = _path(run, target)
        chosen = _vision(run, None)
        writer = _writer(run, target)
        use = _vision(run, writer) if chosen is not None else None
        if use is None:
            self._mark(run, "none", "no vision model on this computer" if chosen is None
                       else "the only vision model wrote the prompt")
            eyes_used = "none" if chosen is None else "same model"
            result = code_look(target, path)
        else:
            self._mark(run, use["model"])
            eyes_used = use["model"]
            try:
                result = _see(run, target, path, use)
            except _Again as why:
                tries = int(check.get("look_tries") or 0) + 1
                if not why.unreadable or tries < UNREADABLE_TRIES:
                    gap = LOOK_AGAIN_S[min(tries - 1, len(LOOK_AGAIN_S) - 1)]
                    run.note(check_id, look_tries=tries, look_error=str(why),
                             look_again_at=run.clock() + gap)
                    return
                result = {"pass": False, "failed": ["unreadable answer"], "why": str(why)}
        cost = result.pop("cost", None)
        summary = dict(result, eyes=eyes_used)
        if not result["pass"]:
            error = "look failed: " + ", ".join(result["failed"])
            run.move(target_id, "check_failed", "retry", error=error, look=summary)
            run.move(check_id, "sending", "sent", "landed", "check_failed", "retry",
                     look=summary)
            return
        new = []
        for line in result.get("mouth") or ():
            repair = "repair-%s-%02d" % (target_id, line["line"])
            if repair not in run.items:
                new.append({"id": repair, "kind": "repair", "counted": True,
                            "note": "Lip sync repair: %s line %d (%s)" % (
                                target.get("note") or target_id, line["line"],
                                line.get("name") or "speaker"),
                            "waits_for": [target_id], "clip": target_id, "mouth_line": line})
        if new:
            run.add(new)
        facts = {"look": summary}
        if cost is not None:
            facts["cost"] = (check.get("cost") or 0) + cost
        run.land(check_id, **facts)


def _see(run, target, path, cfg):
    """The eyes' look at one picture or clip. Raises _Again when the road or its answer is
    unusable, for a later turn."""
    if path is None or not Path(path).is_file():
        return {"pass": False, "failed": ["broken"], "why": "the file is not here"}
    per_call = max(1, int(cfg.get("max_frames") or FRAMES_PER_CALL))
    kind, item_id = target["kind"], target["id"]
    cost = None
    if kind == "picture":
        content, paid = _ask(cfg, LOOK_PROMPT % (
            item_id, target.get("note") or "picture", "The picture itself: one image."),
            [_data_url(path, mimetypes.guess_type(str(path))[0] or "image/png")])
        verdict = _verdict_look(content)
        if verdict is None:
            raise _Again("the eyes' answer could not be read", unreadable=True)
        return dict(verdict, frames=1, calls=1, cost=paid)
    root = run.folder / "looks" / item_id
    try:
        frames = pull_frames(path, root / "frames", fps=CLIP_FPS, most=MAX_CLIP_FRAMES)
    except Exception as why:                       # noqa: BLE001 - no frames means a broken clip
        return {"pass": False, "failed": ["broken"], "why": str(why)}
    failed, answers = [], []
    for chunk in _chunks(frames, per_call):
        content, paid = _ask(cfg, LOOK_PROMPT % (
            item_id, target.get("note") or "clip",
            "One frame for each second of the clip: %d frames." % len(frames)),
            [_data_url(frame) for frame in chunk])
        verdict = _verdict_look(content)
        if verdict is None:
            raise _Again("the eyes' answer could not be read", unreadable=True)
        cost = _add(cost, paid)
        failed += [why for why in verdict["failed"] if why not in failed]
        answers.append(verdict["answers"])
    result = {"pass": not failed, "failed": failed, "answers": answers,
              "frames": len(frames), "calls": len(_chunks(frames, per_call)), "cost": cost}
    if failed:
        return result
    bad = []
    for number, line in enumerate(target.get("lines") or (), 1):
        plan = mouth_plan(line)
        try:
            mouths = pull_frames(path, root / ("mouth-%02d" % number),
                                 start=plan["start_s"], seconds=plan["window_s"],
                                 fps=MOUTH_FPS, most=plan["frames"])
        except Exception as why:                   # noqa: BLE001 - a mouth that cannot be
            return {"pass": False, "failed": ["broken"], "why": str(why),  # pulled is broken
                    "cost": cost}
        name = str(line.get("name") or line.get("who") or line.get("character") or "speaker")
        moving = still = True
        for chunk in _chunks(mouths, per_call):
            content, paid = _ask(cfg, MOUTH_PROMPT % (
                item_id, number, plan["frames"], plan["start_s"], plan["end_s"], name, name),
                [_data_url(frame) for frame in chunk])
            answer = _verdict_mouth(content)
            if answer is None:
                raise _Again("the eyes' answer could not be read", unreadable=True)
            cost = _add(cost, paid)
            result["calls"] += 1
            moving = moving and answer["answers"]["moving"]
            still = still and answer["answers"]["still"]
        if not (moving and still):
            bad.append({"line": number, "name": name, "start_s": plan["start_s"],
                        "end_s": plan["end_s"], "frames": plan["frames"],
                        "moving": moving, "still": still})
    result.update(cost=cost, mouth=bad)
    return result


work = Eyes().work
