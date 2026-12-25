#!/usr/bin/env python3
"""U07, rule R-REG-2: the model lists are refreshed weekly and at run start if older than 7 days.

The refresher reads KIE's documentation index and flags a model our four lists
do not hold as one plain line in the operator's report. Each test runs on a
clean install: a fresh copy of the four lists and Skill 74's scripts in
pytest's own temp folder, with a fake transport. No network, no key, no spend.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u07.py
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
import importlib.util
import io
import json
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_74 = ROOT / "74-kie-live-adapter" / "scripts"
LISTS = (("66-kie-image", "models.json"), ("67-kie-video", "models.json"),
         ("68-kie-audio", "models.json"),
         ("74-kie-live-adapter", "references/kie-model-registry.json"))
INDEX_URL = "https://docs.kie.ai/llms.txt"
NEW_KEY, NEW_TITLE = "acme/acme-drama-engine", "Acme Drama Engine"
NEW_URL = "https://docs.kie.ai/market/acme/acme-drama-engine.md"
DAY = 86400

INDEX = """# Kie.ai docs
## Market
- [HappyWan](https://docs.kie.ai/market/happywan/video.md): Video with reference pictures
- [HappyWan Prime](https://docs.kie.ai/market/happywan/video-prime.md): The higher tier
- [MiniMax H3](https://docs.kie.ai/market/minimax-h3/reference-to-video.md): Lower cost video
- [Nano Banana 3](https://docs.kie.ai/market/google/nano-banana-3.md): Picture maker
- [GPT Image 2.6 Sunburst](https://docs.kie.ai/market/gpt/gpt-image-2-6-sunburst-text-to-image.md): Picture maker
- [ElevenLabs Text to Dialogue](https://docs.kie.ai/market/elevenlabs/text-to-dialogue-v3.md): Voices
- [Wan 3.0](https://docs.kie.ai/market/wan/3-0-video.md): Video
- [Kling Omni](https://docs.kie.ai/market/kling/v3-omni-text-to-video.md): Video
- [Acme Drama Engine](https://docs.kie.ai/market/acme/acme-drama-engine.md): A new video maker
## Not model pages
- [Quickstart](https://docs.kie.ai/market/quickstart.md): guides are not models
- [Common API](https://docs.kie.ai/common-api/get-account-credits.md): account
- [Chinese mirror](https://docs.kie.ai/cn/market/acme/acme-drama-engine.md): skip
- [Callback guide](https://docs.kie.ai/market/get-task-detail.md): skip
"""


class FakeTransport:
    """The KIE index on loopback in memory: records calls, never opens a socket."""

    def __init__(self, body=INDEX.encode("utf-8"), status=200, error=None):
        self.body, self.status, self.error, self.calls = body, status, error, []

    def request(self, method, url, headers=None, body=None, timeout=60, guard=None):
        self.calls.append((method, url))
        if self.error is not None:
            raise self.error
        return self.status, self.body


def _load(path):
    spec = importlib.util.spec_from_file_location("refresh_model_lists_u07", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def install(tmp_path):
    """A clean install: the four lists and Skill 74's scripts in a fresh scratch folder."""
    skills = tmp_path / "skills"
    for skill, rel in LISTS:
        dest = skills / skill / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / skill / rel, dest)
    scripts = skills / "74-kie-live-adapter" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for name in ("refresh_model_lists.py", "kie_live_adapter.py", "build_model_registry.py"):
        shutil.copy(SCRIPTS_74 / name, scripts / name)
    mod = _load(scripts / "refresh_model_lists.py")
    assert Path(mod.default_skills_root()).resolve() == skills.resolve()
    return mod, skills


def test_index_with_one_new_model_is_flagged(install, tmp_path):
    mod, _ = install
    tr = FakeTransport()
    state, report = tmp_path / "state.json", tmp_path / "operator-report.txt"
    out = mod.refresh(now=1_000_000.0, transport=tr, state_path=str(state),
                      report_path=str(report), index_url=INDEX_URL)
    assert tr.calls == [("GET", INDEX_URL)]
    assert (out["ok"], out["refreshed"], out["due"]) == (True, True, True)
    assert [m["key"] for m in out["new_models"]] == [NEW_KEY]
    assert out["models_seen"] == 9
    assert out["lines"] == [mod.plain_line(out["new_models"][0])]
    line = out["lines"][0]
    assert len(line.splitlines()) == 1
    assert NEW_KEY in line and NEW_TITLE in line and NEW_URL in line
    # the operator's report holds exactly this one plain line
    assert report.read_text(encoding="utf-8").splitlines() == [line]
    # nothing we already list is flagged, and guide pages are not models
    for known in ("happywan/video", "minimax-h3/reference-to-video", "google/nano-banana-3",
                  "gpt-image-2-6/sunburst-text-to-image", "elevenlabs/text-to-dialogue-v3",
                  "wan/3-0-video", "kling/v3-omni-text-to-video", "quickstart",
                  "get-task-detail", "common-api"):
        assert known not in line
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert (saved["last_refresh"], saved["models_seen"], saved["new_models"]) == (
        1_000_000.0, 9, [NEW_KEY])


def test_an_index_of_only_listed_models_flags_nothing(install, tmp_path):
    mod, _ = install
    listed = "\n".join(line for line in INDEX.splitlines() if "acme" not in line) + "\n"
    report = tmp_path / "operator-report.txt"
    out = mod.refresh(now=1_000_000.0, transport=FakeTransport(body=listed.encode("utf-8")),
                      state_path=str(tmp_path / "state.json"), report_path=str(report))
    assert (out["ok"], out["refreshed"], out["models_seen"]) == (True, True, 8)
    assert out["new_models"] == [] and out["lines"] == []
    assert not report.exists()


def test_a_planted_missing_row_turns_the_check_red(install, tmp_path):
    mod, skills = install
    # plant: drop nano-banana-3 from every list that holds it. Its docs page is now a model we do not have.
    def _holds_nano(m):
        schema = m.get("schema") if isinstance(m.get("schema"), dict) else {}
        ids = (m.get("canonical_model_id"), m.get("id"), m.get("key"), m.get("model"))
        urls = (m.get("source_url"), schema.get("source_url"))
        return ("nano-banana-3" in ids or "google/nano-banana-3" in ids
                or any(isinstance(u, str) and "/google/nano-banana-3" in u for u in urls))

    for skill, rel in LISTS:
        path = skills / skill / rel
        doc = json.loads(path.read_text(encoding="utf-8"))
        key = next(k for k in ("models", "entries") if isinstance(doc.get(k), list))
        doc[key] = [m for m in doc[key] if not _holds_nano(m)]
        path.write_text(json.dumps(doc), encoding="utf-8")
    report = tmp_path / "operator-report.txt"
    out = mod.refresh(now=1_000_000.0, transport=FakeTransport(),
                      state_path=str(tmp_path / "state.json"), report_path=str(report))
    assert sorted(m["key"] for m in out["new_models"]) == [
        NEW_KEY, "google/nano-banana-3"]
    lines = report.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert any("google/nano-banana-3" in line for line in lines)
    assert any(NEW_KEY in line for line in lines)


def test_refresh_runs_weekly_and_at_run_start_only_after_seven_days(install, tmp_path):
    mod, _ = install
    state, report = tmp_path / "state.json", tmp_path / "operator-report.txt"
    t0 = 2_000_000.0
    first = mod.refresh(now=t0, transport=FakeTransport(),
                        state_path=str(state), report_path=str(report))
    assert (first["ok"], first["refreshed"]) == (True, True)
    for age in (DAY, 3 * DAY, 7 * DAY - 1, 7 * DAY):
        tr = FakeTransport()
        got = mod.refresh(now=t0 + age, transport=tr, state_path=str(state), report_path=str(report))
        assert (got["ok"], got["refreshed"], got["due"], tr.calls) == (True, False, False, []), age
        assert got["new_models"] == [] and got["lines"] == []
    assert json.loads(state.read_text(encoding="utf-8"))["last_refresh"] == t0
    assert len(report.read_text(encoding="utf-8").splitlines()) == 1
    tr = FakeTransport()
    later = mod.refresh(now=t0 + 7 * DAY + 1, transport=tr,
                        state_path=str(state), report_path=str(report))
    assert (later["ok"], later["refreshed"], later["due"], len(tr.calls)) == (True, True, True, 1)
    assert [m["key"] for m in later["new_models"]] == [NEW_KEY]
    assert json.loads(state.read_text(encoding="utf-8"))["last_refresh"] == t0 + 7 * DAY + 1


def test_an_unreachable_index_never_stops_a_run(install, tmp_path):
    mod, _ = install
    state, report = tmp_path / "state.json", tmp_path / "operator-report.txt"
    for tr in (FakeTransport(status=503, body=b"down"),
               FakeTransport(error=RuntimeError("network down"))):
        out = mod.refresh(now=3_000_000.0, transport=tr, state_path=str(state), report_path=str(report))
        assert (out["ok"], out["refreshed"], out["due"]) == (False, False, True)
        assert out["error"] and out["new_models"] == [] and out["lines"] == []
        assert not state.exists() and not report.exists()
    out = mod.refresh(now=3_000_000.0, transport=FakeTransport(body=b"# no model pages here\n"),
                      state_path=str(state), report_path=str(report))
    assert (out["ok"], out["refreshed"]) == (False, False) and not state.exists()
    # a failed check is not recorded as fresh, so the next run start tries again
    good = mod.refresh(now=3_000_000.0, transport=FakeTransport(),
                       state_path=str(state), report_path=str(report))
    assert good["ok"] and good["refreshed"] and [m["key"] for m in good["new_models"]] == [NEW_KEY]


def test_cli_refreshes_when_due_skips_when_fresh_and_forces_on_demand(install, tmp_path):
    mod, _ = install
    state, report = tmp_path / "state.json", tmp_path / "operator-report.txt"
    tr = FakeTransport()
    buf = io.StringIO()
    rc = mod.main(["--now", "4000000", "--state", str(state), "--report", str(report)],
                  transport=tr, out=buf)
    first = json.loads(buf.getvalue())
    assert rc == 0 and (first["ok"], first["refreshed"]) == (True, True)
    assert [m["key"] for m in first["new_models"]] == [NEW_KEY] and len(tr.calls) == 1
    buf = io.StringIO()
    rc = mod.main(["--now", str(4_000_000 + 2 * DAY), "--state", str(state), "--report", str(report)],
                  transport=tr, out=buf)
    second = json.loads(buf.getvalue())
    assert rc == 0 and (second["ok"], second["refreshed"], second["due"]) == (True, False, False)
    assert len(tr.calls) == 1  # fresh: no network call
    tr2 = FakeTransport()
    buf = io.StringIO()
    rc = mod.main(["--now", str(4_000_000 + 2 * DAY), "--state", str(state), "--report", str(report),
                   "--force"], transport=tr2, out=buf)
    assert rc == 0 and json.loads(buf.getvalue())["refreshed"] is True and len(tr2.calls) == 1
