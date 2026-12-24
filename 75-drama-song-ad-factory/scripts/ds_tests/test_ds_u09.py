#!/usr/bin/env python3
"""U09: the ledger, the item list, `factory.py resume`, and the fake KIE and fake writer.

Free: everything talks to the two fakes on this computer; nothing is spent.
Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u09.py
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
sys.path.insert(0, str(CORE))

from engine.testing.fake_kie import FakeClock, FakeKie                # noqa: E402
from engine.testing.fake_writer import FakeWriter                     # noqa: E402

ADAPTER = SKILL.parent / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py"


def ask(url, body=None):
    """One web call to a fake: (status, the answer)."""
    request = urllib.request.Request(url, None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(request, timeout=30) as got:
            return got.status, got.read()
    except urllib.error.HTTPError as no:
        return no.code, no.read()


# ── the fakes every other unit's tests use ──────────────────────────────────

@pytest.mark.skipif(not ADAPTER.is_file(), reason="Skill 74 is not beside this copy")
def test_skill_74_can_run_a_whole_job_on_the_fake_kie(tmp_path):
    with FakeKie() as kie:
        kie.on("take", songs=2, ext=".mp3")
        env = {"KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
               "KIE_LIVE_API_BASE": kie.url, "KIE_LIVE_UPLOAD_BASE": kie.url,
               "KIE_LIVE_MIN_SPACING": "0", "KIE_LIVE_POLL_INITIAL": "0.05",
               "KIE_PROMPT_POLICY_TEST_OFF": "1", "HOME": str(tmp_path),
               "PATH": "/usr/bin:/bin"}

        def adapter(*args):
            ran = subprocess.run([sys.executable, str(ADAPTER)] + list(args), env=env,
                                 capture_output=True, text=True, timeout=60)
            return json.loads(ran.stdout)

        request = tmp_path / "request.json"
        request.write_text(json.dumps({"model": "a/model", "input": {"prompt": "take one"}}))
        saved = adapter("run", "--request", str(request), "--save-dir", str(tmp_path / "out"))
        assert saved["state"] == "success", saved
        assert [Path(p).suffix for p in saved["saved_paths"]] == [".mp3", ".mp3"]
        assert Path(saved["saved_paths"][0]).read_bytes() == kie.jobs[saved["task_id"]]["data"]
        assert adapter("credits")["data"]["credits"] == 999.0
        (tmp_path / "face.png").write_bytes(b"picture")
        assert kie.url in adapter("upload", "--file", str(tmp_path / "face.png")
                                  )["data"]["download_url"]
        kie.credits = 0
        assert adapter("submit", "--request", str(request))["error"]["code"] == 402
        assert (kie.accepted(), len(kie.sends)) == (1, 2)


def test_the_fake_kie_plants_trouble_on_a_clock_the_test_moves():
    clock = FakeClock()
    with FakeKie(clock.time, seconds=30) as kie:
        def send(name):
            return json.loads(ask(kie.url + "/api/v1/jobs/createTask",
                                  {"model": "m", "input": {"item": name}})[1])

        def look(task):
            got = json.loads(ask(kie.url + "/api/v1/jobs/recordInfo?taskId=" + task)[1])
            return got.get("data", got).get("state", got["code"])

        kie.on("busy one", busy=True, for_s=600)
        kie.on("bad one", fail=True, times=1)
        kie.on("lost one", never=True)
        kie.on("slow answer", busy_status=True, times=1)
        assert send("busy one")["code"] == 429 and kie.accepted("busy one") == 0
        tasks = [send(name)["data"]["taskId"]
                 for name in ("bad one", "bad one", "lost one", "slow answer")]
        assert [look(t) for t in tasks] == ["generating"] * 3 + [429]
        clock.sleep(600)
        assert send("busy one")["code"] == 200
        assert [look(t) for t in tasks] == ["fail", "success", "generating", "success"]
        kie.down = True
        assert ask(kie.url + "/api/v1/chat/credit")[0] == 503


def test_the_fake_writer_answers_streams_and_plants_trouble():
    with FakeWriter() as writer:
        def write(words, **more):
            status, got = ask(writer.url + "/v1/chat/completions", dict(
                more, model="fake-writer", messages=[{"role": "user", "content": words}]))
            return got.decode() if more else (status, json.loads(got))

        writer.on("no words", empty=True)
        writer.on("busy", busy=True, times=1)
        assert write("clip 1")[1]["choices"][0]["message"]["content"] == "Fake words for: clip 1"
        assert write("no words")[1]["choices"][0] == {
            "index": 0, "finish_reason": "length", "message": {
                "role": "assistant", "content": "", "reasoning": "Thinking.",
                "reasoning_content": "Thinking."}}
        assert (write("busy")[0], write("busy")[0]) == (429, 200)
        parts = [json.loads(line[6:]) for line in write("clip 2", stream=True).split("\n\n")
                 if line.startswith("data: {")]
        deltas = [p["choices"][0]["delta"] for p in parts]
        assert deltas[0]["reasoning"] == "Thinking."
        assert "".join(d.get("content", "") for d in deltas) == "Fake words for: clip 2"
        assert writer.calls[-1]["body"]["stream"] is True and len(writer.calls) == 5


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
