"""roads.py - the writer road a run uses, chosen from one data file (R-ROAD-1, R-PW-4, R-INT-9).

The order lives in `references/writer-roads.json`, not in this code. For a place
(claude-nine, openclaw, plain-claude-code) the engine tries each road in the file's order:

  * a road whose required key is missing is skipped, never an error (a missing OpenRouter key
    never stops a run);
  * the first road whose tiny test call answers is used, then its checker is tiny-tested too;
  * the checker is never the writer: another model on the road is picked and tiny-tested, and
    only when the computer truly has one working writing model does the run use the same model
    for both. That fallback is marked `checker: same model` in the ledger and the operator's
    report (R-PW-4);
  * when every direct road is gone or silent, the session road is used. It writes one small
    job file per ready text item under <run>/session/jobs/ and reads answers from
    <run>/session/answers/. A chat session is open while <run>/session/open.json is present
    and not `{"open": false}`. With no chat session open the run waits: `waiting_line(run_dir)`
    returns the three-part line from the data file and no error is raised (R-ROAD-1). When the
    session opens, its helpers write the answers and the items finish.

Before a run starts, `prepare(run)` chooses the road, writes `run.lock.json` with the names
the run really uses, and shows the one-time OpenRouter tip on an OpenClaw profile without
OpenRouter. `work(run)` is the engine beat: it prepares a run only when asked (DS_PROFILE or
an order "profile"/"writer_profile" key), resumes from run.lock.json, and carries the session
road. A run with an explicit writer road already on its order is left to writers.py.
"""
from __future__ import annotations

import http.client
import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import ledger, writers

ROAD_FILE = Path(__file__).resolve().parents[3] / "references" / "writer-roads.json"
LOCK = "run.lock.json"
LOCK_SCHEMA = "blackceo.drama-studio.run-lock/v1"
TIPS = "tips.json"
SESSION_DIR = "session"
SESSION_OPEN = "open.json"
RECORD = "operator-report.jsonl"
TINY_WRITER_PROMPT = "Road test. Reply with OK."
TINY_CHECKER_PROMPT = "Road test checker. Reply with PASS."
TINY_TIMEOUT_S = 15.0
MODELS_TIMEOUT_S = 10.0
CHECKER_TRIES = 6                  # at most this many different models tiny-tested as checker

_ALIASES = {"claudenine": "claude-nine", "open-claw": "openclaw",
            "claude-code": "plain-claude-code", "plain": "plain-claude-code"}


# ── the data file and the place ─────────────────────────────────────────────

def load(path=None):
    """The one writer-roads data file, as a plain dict."""
    where = Path(path) if path else ROAD_FILE
    doc = json.loads(where.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or not isinstance(doc.get("profiles"), dict):
        raise ValueError("writer-roads.json has no profiles")
    return doc


def _name(value):
    return str(value or "").strip().lower().replace("_", "-").replace(" ", "-")


def profile_for(order=None, env=None, data=None):
    """Which place this run is on. An explicit order profile or DS_PROFILE wins; else an
    OpenClaw home marks OpenClaw, and anything else is the data file's default profile."""
    env = os.environ if env is None else env
    order = order or {}
    data = load() if data is None else data
    names = data.get("profiles") or {}
    default = data.get("default_profile") or "plain-claude-code"
    if default not in names and names:
        default = next(iter(names))
    asked = order.get("profile") or order.get("writer_profile") or env.get("DS_PROFILE")
    if asked:
        key = _name(asked)
        key = _ALIASES.get(key, key)
        return key if key in names else default
    if env.get("OPENCLAW_HOME") or Path(os.path.expanduser("~/.openclaw")).is_dir():
        if "openclaw" in names:
            return "openclaw"
    return default


def _resolved(road, env, order=None):
    """One road with its address/model taken from the environment where the data file says so."""
    out = dict(road)
    if out.get("from_env"):
        out["url"] = env.get(out.get("url_env") or "") or None
        out["writer"] = env.get(out.get("model_env") or "") or None
        out["checker"] = env.get(out.get("checker_env") or "") or None
        other = (order or {}).get("other_writing_model")
        if isinstance(other, dict):
            for key in ("url", "writer", "checker"):
                if other.get(key):
                    out[key] = other[key]
        if not out.get("url") or not out.get("writer"):
            return None
    elif out.get("url_env") and env.get(out["url_env"]):
        out["url"] = env[out["url_env"]]
    return out


def _headers(road, env):
    key_env = road.get("key_env")
    key = env.get(key_env) if key_env else None
    return ({"Authorization": "Bearer " + key} if key else {}), bool(key)


# ── one tiny test call ──────────────────────────────────────────────────────

def _connection(url, timeout):
    where = urlsplit(url)
    if not where.hostname:
        raise ValueError("no host in road address")
    port = where.port or (443 if where.scheme == "https" else 80)
    conn = (http.client.HTTPSConnection if where.scheme == "https"
            else http.client.HTTPConnection)(where.hostname, port, timeout=timeout)
    return conn, where.path.rstrip("/")


def _models(url, headers):
    """The road's own model list rows; [] when it cannot be read."""
    conn = None
    try:
        conn, base = _connection(url, MODELS_TIMEOUT_S)
        conn.request("GET", base + "/models", headers=headers)
        reply = conn.getresponse()
        body = reply.read()
        if reply.status != 200:
            return []
        rows = json.loads(body or b"{}").get("data") or []
        return [row for row in rows if isinstance(row, dict) and row.get("id")]
    except Exception:                              # noqa: BLE001 - an unreadable list is no list
        return []
    finally:
        if conn is not None:
            conn.close()


def _room_for(rows, model):
    """The road's own output room for this model, or None when the list does not say."""
    for row in rows:
        if row.get("id") == model:
            room = row.get("max_output_tokens") or row.get("max_completion_tokens")
            return room if isinstance(room, int) and room > 1 else None
    return None


def _tiny(url, headers, model, room, prompt):
    """One tiny streamed call down a road. (True, None) when it answers; never raises."""
    conn = None
    try:
        body = writers.request_body(model, [{"role": "user", "content": prompt}],
                                    writers.START_LEVEL, room)
        conn, base = _connection(url, TINY_TIMEOUT_S)
        conn.request("POST", base + "/chat/completions",
                     json.dumps(body, ensure_ascii=False).encode("utf-8"),
                     dict(headers, **{"Content-Type": "application/json"}))
        reply = conn.getresponse()
        reply.read()
        return (True, None) if reply.status == 200 else (False, "answered %s" % reply.status)
    except Exception as why:                       # noqa: BLE001 - a silent road is just skipped
        return False, "%s: %s" % (type(why).__name__, why)
    finally:
        if conn is not None:
            conn.close()


def _unique(rows):
    out = []
    for value in rows:
        if value and value not in out:
            out.append(value)
    return out


# ── choosing the road ───────────────────────────────────────────────────────

def _result(data, profile, road, *, url=None, key_env=None, writer_model=None,
            checker_model=None, writer_models=(), checker_models=(), same_model=False,
            attempts=(), tiny_calls=(), checker_tried=()):
    session = road.get("kind") == "session"
    tip_cfg = data.get("tip") or {}
    rid = road.get("id")
    tip_due = profile in list(tip_cfg.get("profiles") or ()) and rid != tip_cfg.get("road")
    if session:
        writer_model, checker_model, checker = "session", "session-other", (
            "a different model than the writer")
    else:
        checker = "same model" if same_model else checker_model
    return {
        "profile": profile,
        "profile_label": ((data.get("profiles") or {}).get(profile) or {}).get("label", profile),
        "road": rid,
        "label": road.get("label"),
        "kind": "session" if session else "openai",
        "session": session,
        "url": None if session else url,
        "key_env": None if session else key_env,
        "writer_model": writer_model,
        "checker_model": checker_model,
        "checker": checker,
        "writer_models": ["session"] if session else list(writer_models),
        "checker_models": ["session-other"] if session else list(checker_models),
        "checker_same_model": bool(same_model),
        "attempts": list(attempts),
        "tiny_calls": list(tiny_calls),
        "checker_tried": list(checker_tried),
        "tip_due": bool(tip_due),
        "tip": tip_cfg.get("text") if tip_due else None,
        "tip_show_me_how": tip_cfg.get("show_me_how") if tip_due else None,
        "session_wait_line": data.get("session_wait_line"),
    }


def choose(profile=None, order=None, data=None, env=None, clock=time.time):
    """Try each road in the data file's order and use the first that answers its tiny call.

    Missing keys and silent roads are skipped without an error. The writer and checker are
    never the same model unless the road has only one working model; then `checker_same_model`
    is true and the run carries the `checker: same model` mark."""
    env = os.environ if env is None else env
    data = load() if data is None else (load(data) if not isinstance(data, dict) else data)
    profile = profile or profile_for(order, env, data)
    profiles = data.get("profiles") or {}
    if profile not in profiles:
        profile = profile_for(None, env, data)
    roads = data.get("roads") or {}
    order_ids = (profiles.get(profile) or {}).get("order") or ()
    attempts, tiny_calls = [], []
    for rid in order_ids:
        raw = roads.get(rid)
        if not isinstance(raw, dict):
            attempts.append({"road": rid, "answered": False, "why": "not in the road list"})
            continue
        road = _resolved(raw, env, order)
        if road is None:
            attempts.append({"road": rid, "answered": False, "skipped": True,
                             "why": "not set on this computer"})
            continue
        if road.get("kind") == "session":
            attempts.append({"road": rid, "answered": True, "session": True})
            return _result(data, profile, road, attempts=attempts, tiny_calls=tiny_calls)
        key_env, key_required = road.get("key_env"), road.get("key_required")
        headers, has_key = _headers(road, env)
        if key_required is None:
            key_required = bool(key_env)
        if key_required and not has_key:
            attempts.append({"road": rid, "answered": False, "skipped": True,
                             "missing_key": True, "why": "missing key"})
            continue
        url = road.get("url")
        if not url:
            attempts.append({"road": rid, "answered": False, "skipped": True,
                             "why": "no address"})
            continue
        rows = _models(url, headers)
        available = [row["id"] for row in rows]
        writer_candidates = _unique([road.get("writer")] + list(road.get("writer_models") or ()))
        if available:
            writers_in_list = [m for m in writer_candidates if m in available]
            if not writers_in_list:
                attempts.append({"road": rid, "answered": False,
                                 "why": "no writer model in the road's model list"})
                continue
            writer = writers_in_list[0]
        else:
            if not writer_candidates:
                attempts.append({"road": rid, "answered": False, "why": "no writer model"})
                continue
            writer = writer_candidates[0]
        ok, why = _tiny(url, headers, writer, _room_for(rows, writer), TINY_WRITER_PROMPT)
        tiny_calls.append({"road": rid, "model": writer, "role": "writer",
                           "answered": ok, "why": why})
        attempts.append({"road": rid, "answered": ok, "why": why, "writer": writer})
        if not ok:
            continue

        # The checker is never the writer when another model on the road answers (R-PW-4).
        configured = _unique([road.get("checker")] + list(road.get("checker_models") or ()))
        candidates = [m for m in configured if m and m != writer]
        candidates += [m for m in available if m and m != writer and m not in candidates]
        if available:
            candidates = [m for m in candidates if m in available]
        chosen_checker, checker_tried = None, []
        for cand in candidates[:CHECKER_TRIES]:
            ok_c, why_c = _tiny(url, headers, cand, _room_for(rows, cand), TINY_CHECKER_PROMPT)
            tiny_calls.append({"road": rid, "model": cand, "role": "checker",
                               "answered": ok_c, "why": why_c})
            checker_tried.append({"model": cand, "answered": ok_c, "why": why_c})
            if ok_c:
                chosen_checker = cand
                break
        same_model = chosen_checker is None
        if same_model:
            chosen_checker = writer
            checker_models = [writer]
        else:
            checker_models = _unique([chosen_checker] + [m for m in candidates
                                                         if m != chosen_checker])
        writer_models = _unique([writer] + [m for m in writer_candidates if m != writer])
        return _result(data, profile, road, url=url, key_env=key_env,
                       writer_model=writer, checker_model=chosen_checker,
                       writer_models=writer_models, checker_models=checker_models,
                       same_model=same_model, attempts=attempts, tiny_calls=tiny_calls,
                       checker_tried=checker_tried)

    # No direct road was named or answered: the session road.
    session = roads.get("session") or {"id": "session", "kind": "session",
                                       "label": "This chat's own helpers (slowest)"}
    attempts.append({"road": session.get("id", "session"), "answered": True, "session": True})
    return _result(data, profile, session, attempts=attempts, tiny_calls=tiny_calls)


def road_dict(chosen):
    """The writers.py road dict for a chosen road. The session road turns direct writers off."""
    if chosen.get("session"):
        return {"off": True, "session": True, "road": chosen["road"],
                "profile": chosen["profile"], "label": chosen.get("label"),
                "writer_model": chosen.get("writer_model"),
                "checker_model": chosen.get("checker_model")}
    road = {"url": chosen["url"], "model": chosen["writer_model"],
            "writer_models": list(chosen.get("writer_models") or (chosen["writer_model"],)),
            "checker": chosen["checker_model"],
            "checker_models": list(chosen.get("checker_models") or (chosen["checker_model"],)),
            "road": chosen["road"], "profile": chosen["profile"],
            "label": chosen.get("label")}
    if chosen.get("key_env"):
        road["key_env"] = chosen["key_env"]
    if chosen.get("checker_same_model"):
        road["checker_same_model"] = True
    return road


# ── the lock file, the operator report, the one-time tip ───────────────────

def _folder(run_or_dir):
    return Path(getattr(run_or_dir, "folder", run_or_dir))


def lock_for(run_or_dir):
    """The run's lock file, or {} when it has none yet."""
    try:
        doc = json.loads((_folder(run_or_dir) / LOCK).read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_lock(run, chosen):
    folder = _folder(run)
    doc = {"schema": LOCK_SCHEMA, "run": folder.name, "profile": chosen["profile"],
           "road": chosen["road"], "label": chosen.get("label"), "url": chosen.get("url"),
           "key_env": chosen.get("key_env"), "writer_model": chosen.get("writer_model"),
           "checker_model": chosen.get("checker_model"), "checker": chosen.get("checker"),
           "checker_same_model": bool(chosen.get("checker_same_model")),
           "writer_models": list(chosen.get("writer_models") or ()),
           "checker_models": list(chosen.get("checker_models") or ()),
           "session": bool(chosen.get("session")), "chosen_at": run.clock()}
    ledger._replace(folder / LOCK, json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
    return doc


def _road_from_lock(lock):
    if lock.get("session"):
        return {"off": True, "session": True, "road": lock.get("road"),
                "profile": lock.get("profile"), "label": lock.get("label"),
                "writer_model": lock.get("writer_model"),
                "checker_model": lock.get("checker_model")}
    road = {"url": lock.get("url"), "model": lock.get("writer_model"),
            "writer_models": list(lock.get("writer_models") or
                                  ([lock["writer_model"]] if lock.get("writer_model") else [])),
            "checker": lock.get("checker_model"),
            "checker_models": list(lock.get("checker_models") or
                                   ([lock["checker_model"]] if lock.get("checker_model") else [])),
            "road": lock.get("road"), "profile": lock.get("profile"),
            "label": lock.get("label")}
    if lock.get("key_env"):
        road["key_env"] = lock["key_env"]
    if lock.get("checker_same_model"):
        road["checker_same_model"] = True
    return road


def _report(run, kind, **facts):
    """One line in the operator's report (operator-report.jsonl)."""
    path = _folder(run) / RECORD
    path.parent.mkdir(parents=True, exist_ok=True)
    record = dict({"at": run.clock(), "kind": kind, "run": _folder(run).name}, **facts)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _tips_path():
    return ledger.run_root() / TIPS


def _tip_seen(code):
    try:
        doc = json.loads(_tips_path().read_text(encoding="utf-8"))
        return isinstance(doc, dict) and bool(doc.get(code))
    except (OSError, ValueError):
        return False


def _mark_tip(code):
    path = _tips_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            doc = {}
    except (OSError, ValueError):
        doc = {}
    doc[code] = True
    ledger._replace(path, json.dumps(doc, indent=1) + "\n")


def _show_tip_once(run, chosen, data):
    """The OpenRouter tip on an OpenClaw box without OpenRouter: once per box, never an error."""
    if not chosen.get("tip_due"):
        return False
    code = (data.get("tip") or {}).get("code") or "openrouter"
    if _tip_seen(code):
        return False
    _mark_tip(code)
    run.log("tip", code=code, text=chosen.get("tip"),
            show_me_how=chosen.get("tip_show_me_how"))
    return True


def prepare(run, profile=None, data=None, env=None, order=None):
    """Choose the road for this run, write run.lock.json, and mark the ledger.

    Call before "Starting now". The chosen road is put on run.order["writer"] for writers.py.
    A road with one working model is marked `checker: same model` in the ledger and the
    operator's report. The OpenRouter tip is shown once on an OpenClaw box without it."""
    env = os.environ if env is None else env
    data = load() if data is None else (load(data) if not isinstance(data, dict) else data)
    chosen = choose(profile=profile or profile_for(run.order, env, data),
                    order=order if order is not None else run.order, data=data, env=env)
    road = road_dict(chosen)
    run.order = dict(run.order or {})
    run.order["writer"] = road
    lock = _write_lock(run, chosen)
    run.log("road", profile=chosen["profile"], road=chosen["road"],
            writer_model=chosen["writer_model"], checker_model=chosen["checker_model"],
            checker=chosen["checker"], session=bool(chosen["session"]),
            attempts=[{"road": a.get("road"), "answered": a.get("answered"),
                       "why": a.get("why")} for a in chosen.get("attempts") or ()])
    if chosen.get("checker_same_model"):
        run.log("checker", checker="same model", road=chosen["road"],
                writer_model=chosen["writer_model"], checker_model=chosen["checker_model"],
                why="the computer has only one working writing model")
        _report(run, "checker-same-model", road=chosen["road"],
                writer_model=chosen["writer_model"], checker="same model",
                text="checker: same model")
    chosen["tip_shown"] = _show_tip_once(run, chosen, data)
    chosen["lock"] = lock
    return chosen


# ── the session road ────────────────────────────────────────────────────────

def _session_open(run_or_dir):
    path = _folder(run_or_dir) / SESSION_DIR / SESSION_OPEN
    if not path.is_file():
        return False
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return doc.get("open", True) is not False if isinstance(doc, dict) else True


def _has_wait_event(folder):
    try:
        for raw in (Path(folder) / ledger.LEDGER).read_bytes().split(b"\n"):
            try:
                line = json.loads(raw)
            except ValueError:
                continue
            if line.get("event") == "road-wait" and line.get("road") == "session":
                return True
    except OSError:
        return False
    return False


def _log_wait(run, line, data):
    if not _has_wait_event(run.folder):
        run.log("road-wait", road="session", line=line,
                parts=dict(data.get("session_wait_parts") or {}))


def _job_for(run, item):
    name = item["id"]
    brief = item.get("brief") or item.get("note") or name
    guide = writers._guidance(run, name, item)
    return {"id": name, "kind": "text",
            "messages": writers._messages(name, brief, guide, None), "brief": brief,
            "max_chars": item.get("max_chars"), "min_chars": item.get("min_chars"),
            "check_system": writers.CHECK_SYSTEM,
            "checklist": ["fits the length limit", "names only people and places in the bible",
                          "has no empty slot", "follows the template"],
            "created_at": run.clock()}


def _clear_files(jobs, answers, name):
    for path in (jobs / (name + ".json"), answers / (name + ".json")):
        try:
            path.unlink()
        except OSError:
            pass


def _session_work(run, data=None):
    data = load() if data is None else data
    line = data.get("session_wait_line")
    folder = _folder(run)
    jobs, answers = folder / SESSION_DIR / "jobs", folder / SESSION_DIR / "answers"
    writers._land_text_checks(run)
    texts = [item for item in run.items.values() if item["kind"] == "text"]
    pending = [item for item in texts if item["status"] in ("todo", "retry", "writing")]
    if not pending:
        return False
    if not _session_open(folder):
        _log_wait(run, line, data)
        return False

    started = False
    for item in texts:
        name, status = item["id"], item["status"]
        if status in ("todo", "retry") and run.can_start(item):
            jobs.mkdir(parents=True, exist_ok=True)
            job = jobs / (name + ".json")
            if not job.exists():
                ledger._replace(job, json.dumps(_job_for(run, item), ensure_ascii=False) + "\n")
            run.move(name, "writing")
            started = True
        elif status == "writing":
            job, answer = jobs / (name + ".json"), answers / (name + ".json")
            if not job.exists() and not answer.exists():
                jobs.mkdir(parents=True, exist_ok=True)
                ledger._replace(job, json.dumps(_job_for(run, item), ensure_ascii=False) + "\n")
                started = True

    progressed = False
    for item in [one for one in texts if one["status"] == "writing"]:
        name, answer = item["id"], answers / (item["id"] + ".json")
        if not answer.exists():
            continue
        try:
            got = json.loads(answer.read_text(encoding="utf-8"))
            text = got.get("text") if isinstance(got, dict) else None
        except (OSError, ValueError):
            got, text = {}, None
        if not isinstance(text, str):
            run.move(name, "retry", error="the session answer could not be read")
            _clear_files(jobs, answers, name)
            progressed = True
            continue
        picture = name.startswith("prompt-") and not name.startswith("prompt-clip-")
        limit = item.get("max_chars") or (writers.PICTURE_CHARS if picture else writers.CLIP_CHARS)
        problems = writers.code_problems(text, limit, item.get("min_chars") or writers.MIN_CHARS)
        if problems:
            run.move(name, "retry", error="; ".join(problems))
            _clear_files(jobs, answers, name)
            progressed = True
            continue
        writer_model = str(got.get("writer_model") or "session")
        checker_model = str(got.get("checker_model") or "session-other")
        if checker_model == writer_model:
            checker_model = "session-other"
        path = writers._save(run, name, text)
        run.land(name, file=path, writer_model=writer_model, checker_model=checker_model,
                 level="session", rewrites=int(item.get("rewrites") or 0), session=True)
        run.log("writer", item=name, stage="accepted", road="session",
                writer_model=writer_model, checker_model=checker_model, path=path)
        _clear_files(jobs, answers, name)
        progressed = True
    if progressed:
        writers._land_text_checks(run)
    return started or progressed or any(
        one["kind"] == "text" and one["status"] == "writing" for one in run.items.values())


def waiting_line(run_dir, data=None):
    """The three-part line while the session road waits for an open chat; else None."""
    data = load() if data is None else data
    lock = lock_for(run_dir)
    if lock.get("session"):
        return None if _session_open(run_dir) else data.get("session_wait_line")
    try:
        for raw in (Path(run_dir) / ledger.LEDGER).read_bytes().split(b"\n"):
            try:
                line = json.loads(raw)
            except ValueError:
                continue
            if line.get("event") == "plan":
                road = (line.get("order") or {}).get("writer")
                if isinstance(road, dict) and road.get("session"):
                    return None if _session_open(run_dir) else data.get("session_wait_line")
                break
            if line.get("event") == "road-wait" and line.get("line"):
                if not _session_open(run_dir):
                    return line["line"]
    except OSError:
        return None
    return None


progress_line = waiting_line


# ── the engine's turn ───────────────────────────────────────────────────────

def _profile_requested(run, env):
    order = getattr(run, "order", None) or {}
    writer = order.get("writer")
    if isinstance(writer, dict) and writer.get("auto"):
        return True
    return bool(order.get("profile") or order.get("writer_profile") or env.get("DS_PROFILE"))


def work(run):
    """The engine's beat (ledger.py): prepare a run whose order asks for a road, resume a run
    from its lock file, and carry the session road. A run with an explicit writer road on its
    order is left alone; so is a run that never asked for a road."""
    order = getattr(run, "order", None) or {}
    road = order.get("writer")
    if isinstance(road, dict) and road.get("auto"):
        road = None
    if road is None:
        lock = lock_for(run)
        if lock.get("road"):
            road = _road_from_lock(lock)
            run.order = dict(order)
            run.order["writer"] = road
        else:
            env = os.environ
            if not _profile_requested(run, env):
                return False
            chosen = prepare(run, env=env)
            road = (run.order or {}).get("writer")
            if not road:
                return False
            if road.get("session"):
                return _session_work(run)
            return True
    if isinstance(road, dict) and road.get("session"):
        return _session_work(run)
    return False
