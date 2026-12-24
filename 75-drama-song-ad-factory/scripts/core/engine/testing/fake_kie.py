"""fake_kie.py - a pretend KIE for tests. It never leaves this computer and spends nothing.

    with FakeKie() as kie:                      # a small web service on 127.0.0.1
        kie.on("clip-01", fail=True, times=2)   # the first 2 jobs whose request holds "clip-01" fail
        ... run the engine against kie.url ...
        assert kie.accepted("clip-01") == 3

It answers in KIE's own shape (HTTP 200 with a `code` inside), so Skill 74's adapter can be
pointed at it as it is: KIE_LIVE_API_BASE=kie.url and KIE_LIVE_UPLOAD_BASE=kie.url.

What a rule can plant, `on(text in the request, times=how often, for_s=how long, ...)`:
    busy=True          answer 429: nothing is accepted
    busy_status=True   answer 429 when the job is asked about
    fail=True          accept the job, then report it failed
    seconds=30         the job takes this long (kie.seconds is the usual time)
    never=True         the job never finishes
    data=b"..", ext=".mp4", files=2    what the job hands back
    songs=2            hand back this many song takes, in Suno's shape
    sync={...}         answer at once with this, with no task id (word timings do that)
For the whole service: kie.down = True (503 on everything), kie.credits = 0 (402 on a new job).
kie.after_accept(job), when set, runs after KIE's yes and before the yes is sent back: a test can
kill the engine there.
"""
from __future__ import annotations

import http.server
import json
import socketserver
import threading
import time
import urllib.parse


class FakeClock:
    """A clock a test moves by hand: hand `clock.time` and `clock.sleep` to the engine."""

    def __init__(self, now=1_000_000.0):
        self.now = now

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256                       # a burst of 100 calls is normal here

    def server_bind(self):                         # HTTPServer looks its own name up; no lookups here
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class FakeService:
    """The part both fakes share: a loopback web server and the planted rules."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.down = False
        self.rules = []
        self.open = self.most_open = 0             # calls open now; the most at one moment
        self.lock = threading.Lock()
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                fake._serve(self, "GET")

            def do_POST(self):
                fake._serve(self, "POST")

            def log_message(self, *args):
                pass

        self.server = _Server(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def on(self, match, times=None, for_s=None, **do):
        """Plant a rule for every request that holds the text `match`."""
        self.rules.append({"match": match, "left": times, "do": do,
                           "until": None if for_s is None else self.clock() + for_s})

    def rule(self, text, status=False):
        """What is planted for this request; the first live rule wins and is used up by one."""
        for r in self.rules:
            if (r["match"] in text and r["left"] != 0 and ("busy_status" in r["do"]) == status
                    and (r["until"] is None or self.clock() < r["until"])):
                if r["left"]:
                    r["left"] -= 1
                return r["do"]
        return {}

    def _serve(self, web, method):
        body = web.rfile.read(int(web.headers.get("Content-Length") or 0))
        with self.lock:
            self.open += 1
            self.most_open = max(self.most_open, self.open)
        try:
            status, answer, *headers = ((503, {"code": 503, "msg": "Service unavailable"})
                                        if self.down else self.answer(method, web.path, body))
            chunks = [json.dumps(answer).encode()] if isinstance(answer, dict) else (
                [answer] if isinstance(answer, bytes) else answer)
            web.send_response(status)
            for name, value in headers:
                web.send_header(name, value)
            web.end_headers()
            for chunk in chunks:
                web.wfile.write(chunk)
                web.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass                                   # the caller was killed or hung up
        finally:
            with self.lock:
                self.open -= 1


class FakeKie(FakeService):
    def __init__(self, clock=time.time, seconds=0.0):
        super().__init__(clock)
        self.seconds = seconds                     # how long a job takes
        self.credits = 1000.0                      # the balance; each job costs `price`
        self.price = 1.0
        self.sends = []                            # every try: at, model, input, code
        self.jobs = {}                             # task id -> the accepted job
        self.looks = []                            # every status question: (at, task id)
        self.uploads = []                          # every upload: at, name, bytes
        self.after_accept = None

    def accepted(self, text=""):
        """How many jobs KIE said yes to whose request holds this text."""
        return sum(1 for j in self.jobs.values() if text in j["request"])

    def answer(self, method, path, body):
        where = urllib.parse.urlparse(path)
        if where.path == "/api/v1/jobs/createTask":
            return 200, self._create(json.loads(body))
        if where.path == "/api/v1/jobs/recordInfo":
            return 200, self._info(urllib.parse.parse_qs(where.query)["taskId"][0])
        if where.path == "/api/v1/chat/credit":
            return 200, _yes(self.credits)
        if where.path == "/api/v1/common/download-url":
            return 200, _yes(json.loads(body)["url"])
        if where.path == "/api/v1/models":
            return 200, _yes({"models": []})
        if where.path.endswith("/schema"):         # every model takes any input here
            return 200, _yes({"openapi": {"paths": {"/api/v1/jobs/createTask": {"post": {
                "requestBody": {"content": {"application/json": {"schema": {
                    "properties": {"input": {"type": "object"}}}}}}}}}}})
        if where.path.startswith("/files/"):
            return 200, self.jobs[where.path.split("/")[2]]["data"]
        if where.path in ("/api/file-base64-upload", "/api/file-stream-upload",
                          "/api/file-url-upload"):
            return 200, self._upload(body)
        return 404, {"code": 404, "msg": "no such page"}

    def _create(self, asked):
        with self.lock:
            request = json.dumps(asked, sort_keys=True)
            do = self.rule(request)
            code = 429 if do.get("busy") else 402 if self.credits < self.price else 200
            self.sends.append({"at": self.clock(), "model": asked.get("model"),
                               "input": asked.get("input"), "code": code})
            if code != 200:
                return {"code": code, "msg": {429: "Too many requests",
                                              402: "Credits insufficient"}[code]}
            self.credits -= self.price
            task = "fake-%04d" % (len(self.jobs) + 1)
            takes = float("inf") if do.get("never") else do.get("seconds", self.seconds)
            job = dict(do, task_id=task, at=self.clock(), model=asked.get("model"),
                       input=asked.get("input"), request=request,
                       ready_at=self.clock() + takes, credits=self.price,
                       data=do.get("data", ("made by the fake: %s" % request).encode()))
            self.jobs[task] = job
        if self.after_accept:
            self.after_accept(job)
        if "sync" in do:
            return _yes({"code": 200, "msg": "success", "data": do["sync"]})
        return _yes({"taskId": task, "recordId": task})

    def _info(self, task):
        with self.lock:
            self.looks.append((self.clock(), task))
            job = self.jobs.get(task)
            if job is None:
                return {"code": 422, "msg": "recordInfo is null"}
            if self.rule(job["request"], status=True):
                return {"code": 429, "msg": "Too many requests"}
            out = {"taskId": task, "model": job["model"], "state": "generating"}
            if self.clock() >= job["ready_at"]:
                out["creditsConsumed"] = job["credits"]
                if job.get("fail"):
                    out.update(state="fail", failCode="500", failMsg="The job did not work")
                else:
                    links = ["%s/files/%s/%d%s" % (self.url, task, n, job.get("ext", ".bin"))
                             for n in range(1, 1 + job.get("songs", job.get("files", 1)))]
                    result = ({"data": [{"id": "%s-%d" % (task, n), "audio_url": link}
                                        for n, link in enumerate(links, 1)]}
                              if "songs" in job else {"resultUrls": links})
                    out.update(state="success", resultJson=json.dumps(result))
            return _yes(out)

    def _upload(self, body):
        with self.lock:
            try:
                name = json.loads(body).get("fileName", "upload")
            except ValueError:
                name = "upload"
            self.uploads.append({"at": self.clock(), "name": name, "bytes": len(body)})
            return _yes({"downloadUrl": "%s/uploads/%d/%s" % (self.url, len(self.uploads), name),
                         "fileName": name, "fileSize": len(body)})


def _yes(data):
    return {"code": 200, "msg": "success", "data": data}
