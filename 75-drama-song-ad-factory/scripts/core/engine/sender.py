"""sender.py - every KIE job of every open run: send it, look after it, bring its file home.

The door to KIE is Skill 74's own adapter, with the model lists of Skills 66, 67 and 68 behind it.
This file has no web client and no KIE address of its own. It only decides what goes when.

What another part writes on an item, and this one picks up:
    request         {"model": "<id>", "input": {...}}. An item of a KIE kind is sent once it is
                    `ready` and has one. A file on this computer goes into `input` as
                    {"file": "<path>"}, a full path or one from the run folder; it becomes a fresh
                    upload link just before the send. A link written as plain text is sent as it is.
    send_again_at   do not send it before this moment
What this part writes on an item:
    refused         KIE said "not now": the code, why, how often in a row, since when
    send_again_at   when it is sent again
    trouble         after 10 minutes of 429s: what the client reads, in the three plain parts
    links           upload links by file: the url, when, and the size and date of the file
    file, files     what landed, in <run folder>/made/<item id>/ ; `cost` counts KIE credits
    error           why an item is in `retry` for the ladder
An item in `retry` that has a `send_again_at` is only waiting here. Every other one is the ladder's.

KIE's index (https://docs.kie.ai/llms.txt, read 24 December 2026) has no page that lists our jobs, so
a send whose answer got lost stays the ledger's 2-minute case. None of the three upload pages names a
largest file: 10 MB is the advice for base64 (Skill 74 streams what is bigger), 100 MB for a link.
"""
from __future__ import annotations

import collections
import functools
import importlib.util
import os
import random
import sys
import threading
import time
import uuid

ORDER = ("clip", "repair", "sound", "split", "timing", "picture")     # the slowest kind goes first
WAITS_S = (10, 20, 40, 60)     # after a "not now"; the last one again and again: there is no last try
SAY_SO_S = 600                 # this long of 429s in a row, and the client reads why
BUSY = {"what_went_wrong": "The video maker is busy right now. "
                           "One part of your video has to wait a bit longer.",
        "what_to_do": "You do not need to do anything.",
        "getting_back_on_track": "We ask again once a minute until it says yes. "
                                 "The rest of your video goes on, and no work is lost."}
LOOK_GAPS_S = ((30, 5), (180, 10), (float("inf"), 20))     # (a job younger than this, time between looks)
LOOKS_PER_S = 5                # for all jobs of all runs together
EASE_S = 60                    # after a 429 on a look, every gap is twice as long for this long
LINK_GOOD_S = 20 * 3600        # KIE deletes an uploaded file after 24 hours

NO_ANSWER = ("network", "bad_response", "no_answer")       # on a send: nobody knows what KIE did
#: The account or the service is the trouble, not this request: wait, then send the same again.
NOT_NOW = NO_ANSWER + (401, 402, 429, 455, 503, "off", "no_key")


@functools.lru_cache(maxsize=None)
def _skill_74():
    """Skill 74's adapter, with the waiting taken out: when to ask again is decided in this file."""
    from kie_dispatch import resolve_adapter       # the one lookup for every install layout
    path = resolve_adapter()
    if not path:
        raise RuntimeError("Skill 74 (74-kie-live-adapter) is not installed. Nothing can be sent to KIE.")
    spec = importlib.util.spec_from_file_location("kie_live_adapter", path)
    skill = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(skill)

    class Door(skill.Adapter):
        def call(self, *args, **more):             # one question, one answer, one line in the ledger
            return super().call(*args, **dict(more, retry=False))

        def _take_slot(self):                      # slot() took it, before the item was picked
            pass

        def slot(self):
            """Wait for one slot of the counter every skill on this KIE key shares."""
            super()._take_slot()
            return self.result()

        def _limits(self, model):
            """The engine's prompts are short on purpose (R-REF-7, R-CLIP-1): the longest length
            counts as ever, the shortest does not."""
            return dict(super()._limits(model), ceiling_only=True)

        def _prompt_gate(self, model, inp):
            """TV voice lines carry a dialogue list, not a prompt string: gate the length of all
            its lines together against the model's longest length, never skip it. Skill 74's own
            gate (and every other model) is untouched."""
            if model != "elevenlabs/text-to-dialogue-v3" or not isinstance((inp or {}).get("dialogue"), list):
                return super()._prompt_gate(model, inp)
            if self.env.get("KIE_PROMPT_POLICY_TEST_OFF") == "1":
                return None
            texts = [line.get("text") if isinstance(line, dict) else None for line in inp["dialogue"]]
            if not texts or any(not isinstance(t, str) or not t.strip() for t in texts):
                return self.result(state="fail", model_id=model, error={
                    "code": "prompt_missing", "msg": "input.dialogue must have text on every line"},
                    data={"prompt_policy": {"ok": False, "status": "PROMPT_MISSING", "field": "dialogue"}})
            total, mx = sum(len(t) for t in texts), self._limits(model).get("max")
            if not isinstance(mx, int) or isinstance(mx, bool) or mx <= 0:
                mx = skill.policy_limit(model)[0]
            if not isinstance(mx, int) or isinstance(mx, bool) or mx <= 0:
                return self.result(state="fail", model_id=model, error={
                    "code": "prompt_max_unknown",
                    "msg": "prompt maximum UNKNOWN for %s; refusing to pass a prompt with no "
                           "verified maximum" % model},
                    data={"prompt_policy": {"ok": False, "status": "UNKNOWN_MAX", "field": "dialogue",
                                             "chars": total, "max": None}})
            if total > mx:
                self.receipt("prompt_policy", model=model, status="ABOVE_MAX", chars=total, max=mx)
                return self.result(state="fail", model_id=model, error={
                    "code": "prompt_above_max",
                    "msg": "prompt is %d chars; max is %d; CUT exactly %d chars" % (total, mx, total - mx)},
                    data={"prompt_policy": {"ok": False, "status": "ABOVE_MAX", "field": "dialogue",
                                             "chars": total, "max": mx}})
            self.receipt("prompt_policy", model=model, status="VERBATIM_EXEMPT", chars=total, max=mx)
            return self.result(state="validated", model_id=model, data={"prompt_policy": {
                "ok": True, "status": "VERBATIM_EXEMPT", "field": "dialogue", "chars": total, "max": mx}})

        def check(self, request):
            """All that can be checked for free, before a slot is used and a send is written down."""
            if self.mode != "active":
                return self.fail(skill.KieError("off", "Skill 74 is not switched on (%s)" % self.mode))
            if not self.key:
                return self.fail(skill.KieError("no_key", "there is no KIE key on this computer"))
            return self.cmd_submit(request, dry_run=True)

    return Door


def _fill(value, link):
    """A copy of a request with every {"file": path} in it replaced by link(path)."""
    if isinstance(value, dict):
        if set(value) == {"file"}:
            return link(value["file"])
        return {k: _fill(v, link) for k, v in value.items()}
    return [_fill(v, link) for v in value] if isinstance(value, list) else value


def _stamp(path):
    try:
        found = os.stat(path)
    except OSError:
        return None
    return [found.st_size, found.st_mtime_ns]


def _jobs(item):
    """The jobs of this try: the last one sent, and its twin. Older ones failed or were left behind."""
    first = max(n for n, job in enumerate(item["jobs"]) if not job.get("twin"))
    return item["jobs"][first:]


class Sender:
    def __init__(self, sleep=time.sleep):
        self.sleep, self.door, self.lock = sleep, None, threading.Lock()
        self.busy = set()                          # what has a call open right now
        self.line = {}                             # (run, item) -> (Ledger, request): wants a slot
        self.jobs = {}                             # (run, task id) -> (look when, Ledger, item)
        self.looked, self.failed = {}, set()       # by task id
        self.recent = collections.deque(maxlen=LOOKS_PER_S)
        self.eased_until = 0

    def work(self, run):
        """One turn for one run. Every call to KIE goes on a thread of its own."""
        here, now, going = str(run.folder), run.clock(), False
        self.jobs = {key: job for key, job in self.jobs.items() if key[0] != here}
        for item in [i for i in list(run.items.values()) if i["kind"] in ORDER]:
            name, hold = item["id"], item.get("send_again_at") or 0
            if item["status"] == "retry" and hold:
                run.move(name, "ready")
            if item["status"] == "ready" and item.get("request"):
                going, refused = True, item.get("refused")
                if (refused and refused["code"] == 429 and not item.get("trouble")
                        and now - refused["since"] >= SAY_SO_S):
                    run.note(name, trouble=BUSY)
                if now >= hold and (here, name) not in self.line and (here, name) not in self.busy:
                    self._line_up(run, item)
            elif item["status"] == "sent":
                going = True
                self._watch(run, item)
        self._look_round(now)
        if self.line:
            self._go("line", self._send_line)
        return going or any(key[0] == here for key in list(self.busy))

    def _go(self, key, call, *args):
        """Start one call, unless this one is still open.
        shortcut: as wide as what is ready; the memory meter (meter.py) takes hold here."""
        with self.lock:
            if key in self.busy:
                return
            self.busy.add(key)
        self._start(key, call, *args)

    def _start(self, key, call, *args):
        """Run call on a thread of its own; key was put in self.busy by the caller."""
        def carry():
            try:
                call(*args)
            except Exception as why:               # noqa: BLE001 - one bad call never stops the others
                print("sender: %s: %r" % (key, why), file=sys.stderr)
            finally:
                with self.lock:
                    self.busy.discard(key)

        try:
            threading.Thread(target=carry, name="kie-sender", daemon=True).start()
        except RuntimeError:                       # no room for one more thread: not started
            with self.lock:
                self.busy.discard(key)
            raise

    def _ask(self, run, command, *args, **more):
        """One Skill 74 command. Whatever happens, the answer comes back in Skill 74's own shape."""
        try:
            if self.door is None or self.door.mode != "active" or not self.door.key:
                self.door = _skill_74()(sleep=self.sleep, now=run.clock)
            return getattr(self.door, command)(*args, **more)
        except Exception as why:                   # noqa: BLE001 - a call cut off half way, no counter ...
            text = "%s: %s" % (type(why).__name__, why)
            return {"state": "fail", "data": {}, "saved_paths": [], "error": {
                "code": "no_answer", "msg": self.door.redact(text) if self.door else text}}

    # ── sending ─────────────────────────────────────────────────────────────
    def _line_up(self, run, item):
        """Get the item's files to KIE; when every link is fresh, it may stand in line."""
        links, here = {}, str(run.folder)
        _fill(item["request"], lambda file: links.update({file: self._link(run, file)}))
        for file, url in links.items():
            if not url:
                self._go((here, file), self._upload, run, item["id"], file)
        if all(links.values()):
            with self.lock:
                if (here, item["id"]) not in self.line and (here, item["id"]) not in self.busy:
                    self.line[here, item["id"]] = run, _fill(item["request"], links.get)

    def _link(self, run, file):
        """A link to this file that is still good, whichever item it was uploaded for."""
        now, stamp = run.clock(), _stamp(run.folder / file)
        for item in list(run.items.values()):
            link = (item.get("links") or {}).get(file)
            if link and link["stamp"] == stamp and now - link["at"] < LINK_GOOD_S:
                return link["url"]
        return None

    def _upload(self, run, name, file):
        at, stamp = run.clock(), _stamp(run.folder / file)
        got = self._ask(run, "cmd_upload", file=str(run.folder / file),     # a folder of its own: KIE
                        upload_path="drama-studio/" + uuid.uuid4().hex)     # writes over an equal name
        with self.lock:                            # two files of one item can come back together
            item = run.items[name]
            if got["state"] == "success":
                run.note(name, links={**(item.get("links") or {}), file: {
                    "url": got["data"]["download_url"], "at": at, "stamp": stamp}})
            elif item["status"] == "ready" and run.clock() >= (item.get("send_again_at") or 0):
                self._refused(run, name, got)

    def _send_line(self):
        """On one thread: take a slot, then send the slowest kind that is in line, until it is empty."""
        good = set()
        while self.line:
            self._check_line(good)
            if not good:
                continue
            with self.lock:
                run = self.line[next(iter(good))][0]
            slot = self._ask(run, "slot")
            if slot["state"] == "fail":            # no counter, no job
                for key in list(good):
                    with self.lock:
                        queued = self.line.pop(key, None)
                    if queued:
                        self._refused(queued[0], key[1], slot)
                good.clear()
                continue
            with self.lock:                        # one line: the claim and the taking are one step
                key = min((k for k in self.line if k in good), key=lambda k: ORDER.index(
                    self.line[k][0].items[k[1]]["kind"]))
                run, request = self.line.pop(key)
                self.busy.add(key)
                good.remove(key)
            self._start(key, self._send, run, key[1], request)

    def _check_line(self, good):
        for key, (run, request) in list(self.line.items()):
            if key not in good:
                got = self._ask(run, "check", request)
                if got["state"] == "validated":
                    good.add(key)
                else:
                    with self.lock:
                        queued = self.line.pop(key, None)
                    if queued:
                        self._refused(queued[0], key[1], got)

    def _send(self, run, name, request):
        def post():
            got = self._ask(run, "cmd_submit", request)
            if got["state"] == "queued":
                return got["task_id"]
            if got["state"] == "success":          # some calls give the result at once, and no job
                task = "sync-" + uuid.uuid4().hex[:12]
                got = self._ask(run, "cmd_save", task, self._made(run, name), info=got)
                if got["saved_paths"]:
                    return task
                raise RuntimeError("KIE did the work and its answer could not be saved")
            err = got.get("error") or {"code": got.get("state") or "no_answer", "msg": "no reason"}
            if err["code"] in NO_ANSWER:
                raise RuntimeError("no answer from KIE: %s" % err["msg"])
            self._refused(run, name, got)
            return None

        if run.send(name, post) and run.items[name].get("refused"):
            run.note(name, refused=None, send_again_at=None, trouble=None)

    def _refused(self, run, name, got):
        """Nothing was started. "Not now" is waited out and sent again, however long that takes. A
        request that KIE or Skill 74 cannot take is the ladder's to change."""
        err = got.get("error") or {"code": got.get("state") or "no_answer",
                                   "msg": "KIE gave no answer that names a reason"}
        code, why = err["code"], err["msg"]
        item, now = run.items[name], run.clock()
        if code not in NOT_NOW:
            facts = {"error": "%s: %s" % (code, why), "refused": None, "send_again_at": None,
                     "trouble": None}
            if item["status"] == "ready":
                run.move(name, "sending", "retry", **facts)
            else:                                  # Ledger.send is about to move it to `retry`
                run.note(name, **facts)
            return
        was, trouble = item.get("refused") or {}, item.get("trouble")
        if was.get("code") != code:
            was, trouble = {"times": 0, "since": now}, None
        wait = WAITS_S[min(was["times"], len(WAITS_S) - 1)]
        run.note(name, trouble=trouble, send_again_at=now + wait + random.uniform(0, wait / 10),
                 refused={"code": code, "why": why, "times": was["times"] + 1, "since": was["since"]})

    # ── looking after what was sent ─────────────────────────────────────────
    @staticmethod
    def _made(run, name):
        return str(run.folder / "made" / name)

    def _watch(self, run, item):
        """Write down when each job of a sent item is looked at next."""
        for job in _jobs(item):
            task, sent_at = job["task_id"], job["sent_at"]
            if task.startswith("sync-"):           # its file was saved before it was called sent
                folder = run.folder / "made" / item["id"]
                self._came_back(run, item["id"], task, {
                    "data": {"state_raw": "success"}, "error": None,
                    "saved_paths": sorted(str(p) for p in folder.glob(task + "_*"))})
            elif task not in self.failed:
                last = self.looked.get(task, sent_at)
                gap = next(gap for age, gap in LOOK_GAPS_S if last - sent_at < age)
                self.jobs[str(run.folder), task] = (
                    last + gap * (2 if run.clock() < self.eased_until else 1), run, item["id"])

    def _look_round(self, now):
        """Look at what is due, the longest overdue first, never faster than LOOKS_PER_S."""
        for key, (due, run, name) in sorted(self.jobs.items(), key=lambda job: job[1][0]):
            if due > now or (len(self.recent) == LOOKS_PER_S and now - self.recent[0] < 1):
                break
            if key not in self.busy:
                self.recent.append(now)
                self.looked[key[1]] = now
                del self.jobs[key]
                self._go(key, self._look, run, name, key[1])

    def _look(self, run, name, task):
        """One question about one job. A finished one is saved in the same call."""
        self._came_back(run, name, task, self._ask(run, "cmd_save", task, self._made(run, name)))

    def _came_back(self, run, name, task, got):
        with self.lock:                            # a job and its twin can land together
            item, state = run.items[name], got["data"].get("state_raw")
            if item["status"] != "sent":
                return
            if got["saved_paths"]:
                run.land(name, file=got["saved_paths"][0], files=got["saved_paths"],
                         cost=(item["cost"] or 0) + (got.get("credits_consumed") or 0))
            elif state in ("fail", "success"):     # over, and there is nothing to keep
                self.failed.add(task)
                if all(job["task_id"] in self.failed for job in _jobs(item)):
                    why = got["error"] or {"code": "no_file", "msg": "the job is done and made no file"}
                    run.move(name, "retry", error="%s: %s" % (why["code"], why["msg"]),
                             send_again_at=None)   # this one is the ladder's
            elif (got["error"] or {}).get("code") == 429:
                self.eased_until = run.clock() + EASE_S


work = Sender().work
