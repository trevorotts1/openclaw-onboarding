"""writers.py - every text item written at once, thinking on, checked by another model.

A writer is one direct web call to a writing model (`rules`, 3.4). Nothing is sent by an agent
session. The pool is the engine's part for text items: `work(run)` is called every beat
(ledger.py) and starts every text item the meter and the road allow. Width comes from the meter
(`meter.METER.room(run, "writer", how many want to start)`); no fixed number lives here.

The road is a plain dict on the run's order, put there by the road chooser (U11):

    run.order["writer"] = {
        "url":       "http://127.0.0.1:20128/v1",     # .../chat/completions and .../models hang here
        "model":     "ds/deepseek-flash",             # first writer model
        "writer_models": ["ds/deepseek-flash", ...],  # optional: the next writer after 2 rewrites
        "checker":   "openrouter/z-ai/glm-5.3",       # first checker, never the writer (R-PW-4)
        "checker_models": [...],                      # optional: a different checker after 2 more
        "key_env":   "OPENROUTER_API_KEY",            # optional: env var name; the key never is
        "off":       False,                           # True: no words are written (R-WHO-1)
        "guide":     "...",                           # optional extra instructions for every call
    }
An item may carry its own brief: {"brief": "...", "max_chars": 4500}.

What every call does (R-PW-6):
  * Thinking stays on. `level` starts at "high"; "max" is not used for bulk writing; no request
    can carry a thinking-off setting (request_body() refuses any level but max/high/low).
  * Full room: the output limit is the road's own /models answer (max_output_tokens). No number
    is typed here.
  * Streaming: thinking chunks count as a sign of life. A call that says nothing for the first
    30 seconds, or nothing new for 20, is stopped and sent again; the quiet limit doubles on each
    resend (30, 60, 120); after 3 tries the item goes to its next model.
  * Empty-answer guard: a reply with thinking and no words, or cut off because the room ran out,
    writes `thinking_used_all_room` in the ledger and is sent again one level lower (high, then
    low). At the lowest level the item goes to its next model.
  * 429: the answer is waited out (Retry-After, or 2 seconds), the width halves, and it climbs
    back by 10 percent for every clean second. Nothing is dropped.

The writer and the checker (R-PW-7): a failed check rewrites only that item with the checker's
note. After 2 rewrites on the first writer the next writer model is used; after 2 more a
different checker; after 2 more the plain-code checks decide. If the item passes them it is
accepted with the mark `checker disagreed`; if not, it goes back to the start after 15 minutes.

Tests hand the pool a fake road: `Pool(road, clock=..., sleep=...)` with small quiet limits.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import ledger, meter

LEVELS = ("max", "high", "low")    # highest first; "max" is not used for bulk writing
START_LEVEL = "high"
RESENDS = 3                        # tries of one call before the item moves to the next model
FIRST_QUIET_S = 30.0               # nothing at all for this long and the call is stopped
QUIET_S = 20.0                     # nothing new for this long and the call is stopped
LOOKUP_S = 15.0                    # the road's model list must answer within this
REWRITES = 2                       # rewrites before the writer, then the checker, changes
BACKOFF_S = 15 * 60                # R-PW-7: back to the start after this long
STUCK_S = 60.0                     # a call that could not be made is tried again after this
CLIP_CHARS = 4500                  # R-PW-6 rule 3: a clip prompt is at most this long
PICTURE_CHARS = 1500               # ... and a picture prompt at most this long
MIN_CHARS = 8                      # shorter than this is an empty answer
SLOWEST = 0.1                      # the width climbs 10 percent per clean second
GUIDE_CHARS = 6000                 # how much of an earlier item goes into the next one's prompt

WRITE_SYSTEM = ("You write one item of a drama video. Reply with the item's words only: no "
                "headings, no notes, no code fences.")
CHECK_SYSTEM = ("You check one item of writing. Reply PASS, or FAIL: why it does not pass.")
REWRITE_NOTE = "Rewrite it with the checker's note:"
SLOTS = re.compile(r"\[[^\]]*(?:insert|placeholder|todo|tbd)[^\]]*\]|\{[^{}]*\}|TODO|TBD",
                   re.IGNORECASE)

_LOCK = threading.RLock()
_POOLS = {}                        # road as JSON -> Pool, so the model list is read once


class Stuck(Exception):
    """The call could not be made: quiet too long, road refused it, or every level was empty."""


class _Busy(Exception):
    def __init__(self, status, after):
        super().__init__("the road answered %s" % status)
        self.status, self.after = status, after


def request_body(model, messages, level, room=None):
    """The JSON body of one streaming call. Thinking is on, always; an unknown level is refused."""
    if level not in LEVELS:
        raise ValueError("thinking stays on: level must be one of %s" % ", ".join(LEVELS))
    body = {"model": model, "messages": messages, "stream": True,
            "thinking": {"type": "enabled"}, "reasoning": {"effort": level}}
    if room is not None:
        body["max_tokens"] = room
    return body


def thinking_off(body):
    """Every way a request body could mean thinking is off or absent ([] = thinking is on)."""
    bad = []
    if body.get("thinking") is not None and body["thinking"].get("type") != "enabled":
        bad.append("thinking is not enabled")
    for key in ("reasoning", "reasoning_effort"):
        value = body.get(key)
        if value is None:
            continue
        level = value.get("effort") if isinstance(value, dict) else value
        if value is False or level is None or level in ("none", "off", "disabled", "false"):
            bad.append("%s does not ask for thinking" % key)
        elif isinstance(value, dict) and value.get("enabled") is False:
            bad.append("%s is disabled" % key)
    if "enable_thinking" in body and body["enable_thinking"] is not True:
        bad.append("enable_thinking is off")
    return bad


def code_problems(text, limit, min_chars=MIN_CHARS):
    """Every check plain code can do on a written item ([] = it passes them all)."""
    bad = []
    words = text or ""
    if not words.strip():
        bad.append("the item is empty")
    elif len(words.strip()) < min_chars:
        bad.append("shorter than %d characters" % min_chars)
    if len(words) > limit:
        bad.append("longer than %d characters" % limit)
    if SLOTS.search(words):
        bad.append("an empty slot is left in it")
    if "Brief:" in words:
        bad.append("it repeats the instructions instead of the item")
    return bad


class Pool:
    """Writers and checkers for one road. One pool lives in the engine's process."""

    def __init__(self, road, clock=time.time, sleep=time.sleep,
                 first_s=FIRST_QUIET_S, quiet_s=QUIET_S,
                 clip_chars=CLIP_CHARS, picture_chars=PICTURE_CHARS, headers=None):
        self.road = _road(road)
        self.clock, self.sleep = clock, sleep
        self.first_s, self.quiet_s = first_s, quiet_s
        self.clip_chars, self.picture_chars = clip_chars, picture_chars
        self.headers = dict(headers or {})
        key = os.environ.get(self.road.get("key_env") or "", "")
        if key:
            self.headers["Authorization"] = "Bearer " + key
        self._models = None
        self._open = self._peak = 0
        self._shed = None
        self._clean_since = None
        self._until = {}
        self._lock = threading.RLock()

    # ── the road ────────────────────────────────────────────────────────────
    def _url(self, page):
        return self.road["url"].rstrip("/") + "/" + page

    def _head(self):
        return dict(self.headers, **{"Content-Type": "application/json"})

    def models(self):
        """The road's own model list. Read once; every number in a call comes from here."""
        with self._lock:
            if self._models is not None:
                return self._models
        conn, path = _connection(self._url("models"), LOOKUP_S)
        try:
            conn.request("GET", path, headers=self.headers)
            answer = conn.getresponse()
            rows = json.loads(answer.read() or b"{}").get("data") or []
            if answer.status != 200:
                raise OSError("the model list answered %s" % answer.status)
        finally:
            conn.close()
        with self._lock:
            self._models = rows
        return rows

    def room_for(self, model):
        """The largest output the road's model list gives this model, or None when it says none."""
        rows = self.models()
        row = next((m for m in rows if m.get("id") == model), None)
        if row is None and rows:
            row = rows[0]
        room = (row or {}).get("max_output_tokens") or (row or {}).get("max_completion_tokens")
        if isinstance(room, int) and room > 1:
            return room
        return None

    def _writers(self):
        return list(self.road["writer_models"]) or ["default"]

    def _writer(self, step):
        rows = self._writers()
        return rows[step] if step < len(rows) else rows[-1]

    def _checker(self, step, writer):
        """A checker that is not the writer when the road offers one (R-PW-4 is U11's choice)."""
        rows = self.road["checker_models"]
        pick = rows[step] if step < len(rows) else (rows[-1] if rows else None)
        if pick is None:
            return None
        if pick != writer:
            return pick
        other = next((m for m in rows if m != writer), None)
        if other is None:
            other = next((m for m in self.road["writer_models"] if m != writer), None)
        return other or pick

    # ── how wide the road is now ────────────────────────────────────────────
    def ceiling(self):
        """How many calls the road lets through now, or None before any 429."""
        with self._lock:
            if self._shed is None:
                return None
            if self._clean_since is None:
                return self._shed
            clean = max(0.0, self.clock() - self._clean_since)
            return max(1, int(self._shed * ((1.0 + SLOWEST) ** clean)))

    def open_now(self):
        with self._lock:
            return self._open

    def not_before(self, run, name):
        """When a backed-off item may start again (0 = now)."""
        return self._until.get((str(getattr(run, "folder", None)), name), 0.0)

    def _busy(self, after):
        """A 429 from the road: halve how many calls are open, and note when to try again.
        A second 429 after a clean second halves again; 429s with no clean answer between them
        keep the width where it is, so a busy road cannot shrink the width for ever."""
        with self._lock:
            now, was_until = self.clock(), self._until.get("road", 0.0)
            clean = 0.0 if self._clean_since is None else now - self._clean_since
            if self._shed is None:
                self._shed = max(1, int(max(self._open, self._peak) * 0.5))
                self._peak, self._clean_since = 0, None
            elif now >= was_until and clean >= 1.0:
                self._shed = max(1, int(self._shed * 0.5))
                self._clean_since = None
            self._until["road"] = max(was_until, now + (after or 2.0))

    def _ok(self):
        with self._lock:
            if self._shed is not None and self._clean_since is None:
                self._clean_since = self.clock()

    def _wait_road(self):
        while True:
            left = self._until.get("road", 0.0) - self.clock()
            if left <= 0:
                return
            self.sleep(left)

    def _wait(self, key):
        left = self._until.get(key, 0.0) - self.clock()
        if left > 0:
            self.sleep(left)

    # ── one item ────────────────────────────────────────────────────────────
    def write(self, run, name):
        """One text item, on a thread of its own (started by work()). Never raises."""
        with self._lock:
            self._open += 1
            self._peak = max(self._peak, self._open)
        folder = str(getattr(run, "folder", None))
        try:
            self._run(run, name)
        except Exception as why:                       # noqa: BLE001 - a call never ends the run
            try:
                item = run.items[name]
                run.log("writer", item=name, stuck=repr(why), error=True)
                if item["status"] == "writing":
                    until = self.clock() + STUCK_S
                    self._until[(folder, name)] = until
                    run.move(name, "retry", error=repr(why), back_off_s=STUCK_S,
                             retry_at=until)
            except Exception:                          # noqa: BLE001 - the ledger said its last
                pass
        finally:
            with self._lock:
                self._open -= 1

    def _run(self, run, name):
        folder = str(getattr(run, "folder", None))
        key = (folder, name)
        item = run.items[name]
        brief = item.get("brief") or item.get("note") or name
        guide = _guidance(run, name, item)
        picture = name.startswith("prompt-") and not name.startswith("prompt-clip-")
        limit = item.get("max_chars") or (self.picture_chars if picture else self.clip_chars)
        min_chars = item.get("min_chars") or MIN_CHARS

        def note(**facts):
            run.note(name, **facts)

        self._wait(key)
        draft, level, note_text = None, START_LEVEL, None
        writer_step = checker_step = rewrites = 0
        used = {"writer_model": None, "checker_model": None}
        while True:
            if draft is None:
                while True:
                    writer = self._writer(writer_step)
                    try:
                        draft, level = self._call(
                            run, name, note, _messages(name, brief, guide, note_text),
                            writer, level, "writer", key)
                        break
                    except Stuck:
                        if writer_step + 1 >= len(self.road["writer_models"]):
                            raise
                        writer_step, level = writer_step + 1, START_LEVEL
                used["writer_model"] = self._writer(writer_step)
                problems = code_problems(draft, limit, min_chars)
            if problems:
                ok, verdict = False, "; ".join(problems)
            else:
                writer = self._writer(writer_step)
                checker = self._checker(checker_step, writer)
                if checker is None:
                    ok, verdict = True, None
                else:
                    while True:
                        try:
                            reply, _ = self._call(
                                run, name, note, _check_messages(name, brief, guide, draft),
                                checker, START_LEVEL, "checker", key)
                            break
                        except Stuck:
                            if checker_step + 1 >= len(self.road["checker_models"]):
                                raise
                            checker_step += 1
                            checker = self._checker(checker_step, writer)
                    used["checker_model"] = checker
                    ok, verdict = _verdict(reply)
            if ok:
                path = _save(run, name, draft)
                run.land(name, file=path, rewrites=rewrites, level=level,
                         writer_model=used["writer_model"], checker_model=used["checker_model"])
                run.log("writer", item=name, stage="accepted", rewrites=rewrites,
                        level=level, path=path)
                return
            if rewrites >= REWRITES * len(LEVELS):
                accepted = not code_problems(draft, limit, min_chars)
                mark = "checker disagreed" if accepted else "checker disagreed, code check failed"
                run.log("writer", item=name, stage="decided", accepted=accepted, mark=mark,
                        rewrites=rewrites, note=verdict)
                if accepted:
                    path = _save(run, name, draft)
                    run.land(name, file=path, rewrites=rewrites, level=level,
                             accepted=True, checker_disagreed=True, mark=mark,
                             writer_model=used["writer_model"],
                             checker_model=used["checker_model"])
                    return
                until = self.clock() + BACKOFF_S
                self._until[key] = until
                run.move(name, "retry", accepted=False, checker_disagreed=True, mark=mark,
                         rewrites=rewrites, back_off_s=BACKOFF_S, retry_at=until)
                run.log("writer", item=name, stage="back off", rewrites=rewrites,
                        back_off_s=BACKOFF_S, retry_at=until)
                return
            rewrites += 1
            if rewrites <= REWRITES:
                writer_step = 0
            elif rewrites <= 2 * REWRITES:
                writer_step = 1
            checker_step = 0 if rewrites <= 2 * REWRITES else 1
            note_text = verdict
            run.log("writer", item=name, stage="rewrite", rewrite=rewrites,
                    writer_model=self._writer(writer_step),
                    checker_model=self._checker(checker_step, self._writer(writer_step)),
                    note=verdict)
            draft = None

    def _call(self, run, name, note, messages, model, level, kind, key):
        """One direct call with the quiet limit, resends, the empty-answer guard and 429 waits."""
        for attempt in range(RESENDS + 1):
            first = self.first_s * (1 + attempt)
            quiet = self.quiet_s * (1 + attempt)
            cur, stopped = level, False
            while cur is not None:
                note(**{kind + "_level": cur, kind + "_model": model})
                body = request_body(model, messages, cur, self.room_for(model))
                run.log(kind, item=name, model=model, level=cur, try_no=attempt + 1,
                        stage="call")
                try:
                    text, finish, thought = self._ask(run, name, model, cur, attempt + 1,
                                                      kind, body, first, quiet)
                except Stuck as why:
                    run.log(kind, item=name, model=model, level=cur, try_no=attempt + 1,
                            stage="stopped", why=str(why))
                    stopped = True
                    break
                if _cut_off(text, finish):
                    run.log("thinking_used_all_room", item=name, model=model, level=cur,
                            finish=finish, thought=bool(thought))
                    note(thinking_used_all_room=cur)
                    cur = _lower(cur)
                    continue
                note(**{kind + "_level": cur, kind + "_model": model, kind + "_done": True})
                return text, cur
            if not stopped:
                raise Stuck("thinking used the room at every level")
            self._wait(key)                          # the quiet limit doubles on the resend
        raise Stuck("the road gave no words in %d tries" % (RESENDS + 1))

    def _ask(self, run, name, model, level, try_no, kind, body, first, quiet):
        while True:
            self._wait_road()
            try:
                got = _stream(self._url("chat/completions"), self._head(), body, first, quiet)
                self._ok()
                return got
            except _Busy as busy:
                self._busy(busy.after)
                run.log(kind, item=name, model=model, level=level, try_no=try_no,
                        stage="429", status=busy.status, retry_after=busy.after)


# ── one streaming call ──────────────────────────────────────────────────────

def _connection(url, timeout):
    where = urlsplit(url)
    if not where.hostname:
        raise ValueError("no host in road address")
    port = where.port or (443 if where.scheme == "https" else 80)
    conn = (http.client.HTTPSConnection if where.scheme == "https"
            else http.client.HTTPConnection)(where.hostname, port, timeout=timeout)
    return conn, where.path.rstrip("/")


def _stream(url, headers, body, first_s, quiet_s):
    """POST a streamed chat completion. Returns (words, finish_reason, thinking)."""
    where = urlsplit(url)
    conn, _ = _connection(url, first_s)
    words, thought, finish = [], [], None
    try:
        try:
            conn.request("POST", where.path + ("?" + where.query if where.query else ""),
                         json.dumps(body, ensure_ascii=False).encode("utf-8"), headers)
            reply = conn.getresponse()
        except (OSError, http.client.HTTPException) as why:
            raise Stuck("no answer: %r" % (why,))
        if reply.status != 200:
            after = _seconds(reply.getheader("Retry-After"))
            if reply.status in (408, 409, 425, 429) or reply.status >= 500:
                raise _Busy(reply.status, after)
            raise Stuck("the road answered %s" % reply.status)
        sock = reply.fp.raw._sock
        seen = False
        while True:
            sock.settimeout(first_s if not seen else quiet_s)
            try:
                raw = reply.readline()
            except (socket.timeout, TimeoutError):
                raise Stuck("quiet limit")
            except (OSError, http.client.HTTPException) as why:
                raise Stuck("the stream broke: %r" % (why,))
            if not raw:
                break
            seen = True
            line = raw.strip()
            if line.startswith(b"data:"):
                data = line[5:].strip()
                if data == b"[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                finish = _take(chunk, words, thought, finish)
            elif line.startswith(b"{"):
                try:
                    finish = _take(json.loads(line), words, thought, finish)
                except ValueError:
                    continue
        return "".join(words), finish, "".join(thought)
    finally:
        conn.close()


def _take(chunk, words, thought, finish):
    for pick in chunk.get("choices") or ():
        piece = pick.get("delta") or pick.get("message") or {}
        words.append(piece.get("content") or "")
        thought.append(piece.get("reasoning_content") or piece.get("reasoning") or "")
        finish = pick.get("finish_reason") or finish
    return finish


def _seconds(header):
    try:
        return float(header) if header is not None else None
    except ValueError:
        return None


def _cut_off(text, finish):
    """Thinking used the room: no words, or the words stopped because the room ran out."""
    return finish == "length" or not (text or "").strip()


def _lower(level):
    nxt = LEVELS.index(level) + 1
    return LEVELS[nxt] if nxt < len(LEVELS) else None


# ── the words around one item ───────────────────────────────────────────────

def _messages(name, brief, guide, note_text):
    said = "WRITE %s\nBrief: %s\nGuidance: %s" % (name, brief, guide or "none")
    if note_text:
        said += "\n%s %s" % (REWRITE_NOTE, note_text)
    return [{"role": "system", "content": WRITE_SYSTEM}, {"role": "user", "content": said}]


def _check_messages(name, brief, guide, draft):
    said = "CHECK %s\nBrief: %s\nChecklist: %s\nDraft:\n%s" % (name, brief, guide or "none", draft)
    return [{"role": "system", "content": CHECK_SYSTEM}, {"role": "user", "content": said}]


def _verdict(reply):
    """(ok, why) from a checker's reply. PASS or no FAIL means it passed."""
    lines = (reply or "").strip().splitlines()
    for line in lines:
        if line.strip().upper().startswith("FAIL"):
            why = line.split(":", 1)[1].strip() if ":" in line else "the checker said no"
            return False, why or "the checker said no"
    return True, None


def _guidance(run, name, item):
    """What this item reads: the writer guide on the order, then what it waits for is done."""
    order = getattr(run, "order", None) or {}
    parts = []
    guide = (order.get("writer") or {}).get("guide")
    if guide:
        parts.append(str(guide))
    for other in run.items.values():
        if other["id"] in item.get("waits_for", ()) and other["id"] in run.items:
            if other["id"] == name:
                continue
            if other.get("file"):
                try:
                    parts.append("%s:\n%s" % (other["id"], Path(other["file"]).read_text(
                        encoding="utf-8")[-GUIDE_CHARS:]))
                except OSError:
                    continue
    return "\n\n".join(parts)


def _save(run, name, text):
    folder = getattr(run, "folder", None)
    if folder is None:
        return None
    words = Path(folder) / "words"
    words.mkdir(parents=True, exist_ok=True)
    path = words / (name + ".txt")
    ledger._replace(path, text)
    return str(path)


def _land_text_checks(run):
    """The free look the planner put beside a text item passes when the item does. The engine's
    own beat moves it to ready; this lands it, in the engine's thread (never beside a writer)."""
    for item in list(run.items.values()):
        name = item["id"]
        if item["kind"] != "check" or not name.startswith("check-") or item["status"] != "ready":
            continue
        target = run.items.get(name[6:])
        if target is None or target["kind"] != "text" or target["status"] not in (
                "landed", "checked", "done"):
            continue
        facts = {"rewrites": target.get("rewrites", 0)}
        if target.get("checker_disagreed"):
            facts.update(checker_disagreed=True, mark=target.get("mark"))
        run.land(name, **facts)


# ── the engine's turn ───────────────────────────────────────────────────────

def _road(road):
    if isinstance(road, str):
        road = {"url": road}
    if not isinstance(road, dict):
        raise ValueError("a writer road is a dict or a url")
    out = dict(road)
    if not out.get("url"):
        raise ValueError("a writer road needs a url")
    rows = ([out["model"]] if out.get("model") else []) + list(out.get("writer_models") or ())
    out["writer_models"] = [m for i, m in enumerate(rows) if m and m not in rows[:i]]
    checks = ([out["checker"]] if out.get("checker") else []) + list(out.get("checker_models") or ())
    out["checker_models"] = [m for i, m in enumerate(checks) if m and m not in checks[:i]]
    return out


def road_for(run):
    """The writer road on this run's order, or None when the road is turned off."""
    road = (getattr(run, "order", None) or {}).get("writer")
    if not road or (isinstance(road, dict) and road.get("off")):
        return None
    return road


def pool_for(run):
    """The one Pool for this run's road, or None when the writer road is turned off."""
    road = road_for(run)
    if road is None:
        return None
    tag = json.dumps(road, sort_keys=True, default=str)
    with _LOCK:
        if tag not in _POOLS:
            _POOLS[tag] = Pool(road)
        return _POOLS[tag]


def work(run):
    """The engine's turn (ledger.py): start every text item the meter and the road allow.
    True while any writer or checker call of this run is still open. A run with the road turned
    off, or with no text items left, does nothing (R-WHO-1)."""
    pool = pool_for(run)
    if pool is None:
        return False
    _land_text_checks(run)
    now, free, going = run.clock(), [], 0
    for item in list(run.items.values()):
        if item["kind"] != "text":
            continue
        state = item["status"]
        if state == "writing":
            going += 1
        elif state == "todo" and run.can_start(item):
            free.append(item["id"])
        elif state == "retry" and now >= pool.not_before(run, item["id"]):
            free.append(item["id"])
    if free:
        want = meter.METER.room(run, "writer", len(free))
        cap = pool.ceiling()
        if cap is not None:
            want = min(want, max(0, cap - max(pool.open_now(), going)))
        for name in free[:want]:
            run.move(name, "writing")
            meter.METER.start(run, "writer", pool.write, run, name)
            going += 1
    return bool(going)
