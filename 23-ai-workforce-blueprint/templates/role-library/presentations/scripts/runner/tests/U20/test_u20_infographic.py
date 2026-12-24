"""U20-AT55 (infographic row): one picture, passes the picture check.

A file that exists is not done: the wrong shape, a picture too small to be real, or a failed
picture check keeps the lane out of done and sends the unit back to be rebuilt.
"""
import json
import sys
import threading
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import build_infographic as bi  # noqa: E402
import harness as H  # noqa: E402
import prompt_gate as pg  # noqa: E402
from runner.lanes import extras  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner  # noqa: E402


def run_unit(unit, run_dir, writer=None, inputs=None, **changes):
    fields = dict(unit=unit, run_dir=Path(run_dir), inputs=inputs or {}, writer=writer,
                  write_line=lambda line: None,
                  run_program=changes.pop("run_program", lambda argv: None),
                  alive=lambda: None, overdue=lambda: False)
    fields.update(changes)
    return unit_api.run_once(unit_api.Given(**fields))


def unit_named(name, run_dir, asked=("infographic",)):
    for unit in extras.units(Path(run_dir), list(asked)):
        if unit.name == name:
            return unit
    raise KeyError(name)


def fake_infographic(monkeypatch, shapes):
    """Stub the paid KIE path: each call draws the next shape as the returned picture."""
    lock = threading.Lock()
    calls = {"submits": 0}

    def submit(prompt, api_key, logo_url=None, model_t2i=None, model_i2i=None, aspect_ratio=None, turn_taken=False):
        with lock:
            calls["submits"] += 1
            return "task-%d" % calls["submits"]

    def http(method, url, api_key, body=None):
        return {"code": 200, "data": {"state": "success",
                                      "resultJson": json.dumps({"resultUrls": ["https://cdn.example/inf.png"]})}}

    def download(url, dest, api_key):
        with lock:
            index = min(calls["submits"], len(shapes)) - 1
            size = shapes[index]
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(H.png_bytes(size[0], size[1]))
        return Path(dest).stat().st_size

    monkeypatch.setattr(extras, "_take_turn", lambda key, kind="workbook": None)
    monkeypatch.setattr(extras, "_release_turn", lambda lease: None)
    monkeypatch.setattr(bi, "load_api_key", lambda: "fake-kie-key")
    monkeypatch.setattr(bi, "submit_task", submit)
    monkeypatch.setattr(bi, "_http_json", http)
    monkeypatch.setattr(bi, "download_image", download)
    return calls


# R53 + AT55: one picture, passes the picture check.

def test_infographic_prompt_clears_the_shared_rich_prompt_gate(tmp_path):
    run_dir = H.make_run(tmp_path)
    prompt = extras.infographic_prompt(run_dir)
    assert len(prompt.strip()) >= 16000
    assert pg.prompt_problems(prompt.strip()) == []
    assert H.PROMISE.rstrip(".") in prompt
    assert "Five short lessons" in prompt and "$497" in prompt


def test_infographic_wrong_shape_fails_and_the_unit_is_rebuilt(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path)
    calls = fake_infographic(monkeypatch, [(1920, 1080), (1440, 2560)])
    unit = unit_named("infographic/main", run_dir)
    first = run_unit(unit, run_dir)
    assert isinstance(first, unit_api.Failed)
    assert H.plain(first.reason), first.reason
    assert "shape" in first.reason.lower()
    assert not (run_dir / "extras" / "infographic.png").exists()
    assert extras.verify(run_dir, ["infographic"]), "lane is not done after a refused picture"

    second = run_unit(unit, run_dir, last_reason=first.reason)
    assert isinstance(second, unit_api.Done), getattr(second, "reason", second)
    assert (run_dir / "extras" / "infographic.png").is_file()
    assert calls["submits"] == 2, "the picture unit was rebuilt"
    assert all(p["unit"] != "infographic/main" for p in extras.verify(run_dir, ["infographic"]))
    assert any(p["unit"] == "infographic_check/main" for p in extras.verify(run_dir, ["infographic"]))


def test_infographic_too_small_fails_plainly(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path)

    def submit(prompt, api_key, logo_url=None, model_t2i=None, model_i2i=None, aspect_ratio=None, turn_taken=False):
        return "task-1"

    def http(method, url, api_key, body=None):
        return {"code": 200, "data": {"state": "success",
                                      "resultJson": json.dumps({"resultUrls": ["https://cdn.example/inf.png"]})}}

    def download(url, dest, api_key):
        Path(dest).write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 100)  # under the picture floor
        return Path(dest).stat().st_size

    monkeypatch.setattr(extras, "_take_turn", lambda key, kind="workbook": None)
    monkeypatch.setattr(extras, "_release_turn", lambda lease: None)
    monkeypatch.setattr(bi, "load_api_key", lambda: "fake-kie-key")
    monkeypatch.setattr(bi, "submit_task", submit)
    monkeypatch.setattr(bi, "_http_json", http)
    monkeypatch.setattr(bi, "download_image", download)
    result = run_unit(unit_named("infographic/main", run_dir), run_dir)
    assert isinstance(result, unit_api.Failed)
    assert H.plain(result.reason), result.reason
    assert not (run_dir / "extras" / "infographic.png").exists()


def test_picture_check_that_fails_sends_the_picture_back_and_rebuilds_it(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, asked=("infographic",))
    calls = fake_infographic(monkeypatch, [(1440, 2560)])
    writer = H.FakeWriter([
        json.dumps({"pass": False, "reason": "the checklist words are garbled"}),
        json.dumps({"pass": True, "reason": "the words read cleanly and match the brand"}),
    ])
    runner = Runner(run_dir, modules=[H.plan_module(), extras], writer=writer, provider_limit=20,
                    safe_width=H.FakeRoom(), money=MoneyGuard(50.0))
    summary = runner.run()
    assert summary["state"] == "done", summary
    lines = read_lines(run_dir / "ledger.jsonl")
    redo = [l for l in lines if l["event"] == "failed" and l.get("redo")]
    assert redo and redo[0]["unit"] == "infographic_check/main"
    assert redo[0]["redo"] == "infographic/main"
    assert calls["submits"] == 2, "the picture was rebuilt after the check failed it"
    started = [l for l in lines if l["event"] == "started" and l["unit"] == "infographic/main"]
    assert len(started) == 2
    assert len(writer.calls) == 2 and writer.calls[0]["pictures"], "the checker was shown the picture"
    check = json.loads((run_dir / "checks" / "infographic-check.json").read_text(encoding="utf-8"))
    assert check["pass"] is True
    assert check["sha256"] == extras._sha256(run_dir / "extras" / "infographic.png")
    assert extras.verify(run_dir, ["infographic"]) == []


def test_bundle_step_catches_a_bad_infographic_picture_that_exists(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path)
    fake_infographic(monkeypatch, [(1440, 2560)])
    assert isinstance(run_unit(unit_named("infographic/main", run_dir), run_dir), unit_api.Done)
    png = run_dir / "extras" / "infographic.png"
    check = {"pass": True, "sha256": extras._sha256(png), "notes": "looks right"}
    (run_dir / "checks" / "infographic-check.json").write_text(json.dumps(check), encoding="utf-8")
    assert extras.verify(run_dir, ["infographic"]) == []

    # Same file name, exists, wrong shape: the bundle step refuses it and names the unit.
    png.write_bytes(H.png_bytes(1920, 1080))
    problems = extras.verify(run_dir, ["infographic"])
    units = {p["unit"] for p in problems}
    assert "infographic/main" in units and "infographic_check/main" in units

    # A fresh good picture (different bytes) without a matching check is not done either.
    png.write_bytes(H.png_bytes(1440, 2560, floor=120_000))
    problems = extras.verify(run_dir, ["infographic"])
    assert [p["unit"] for p in problems] == ["infographic_check/main"]


def test_refused_start_carries_its_tag_on_every_clear_refusal(tmp_path, monkeypatch):
    # U20-D1: a start the service clearly refused must close its tag, so the
    # next try never mistakes it for a lost paid job (possible_double_pay).
    for index, (message, ask, hold) in enumerate([
            ("HTTP 401 refused", "key_refused", None),
            ("HTTP 402 balance gone", "credits_out", None),
            ("HTTP 429 too many", None, "kie")]):
        run_dir = H.make_run(tmp_path / str(index))

        def submit(prompt, api_key, logo_url=None, turn_taken=False, _m=message):
            raise RuntimeError(_m)

        monkeypatch.setattr(extras, "_take_turn", lambda key, kind="workbook": None)
        monkeypatch.setattr(extras, "_release_turn", lambda lease: None)
        monkeypatch.setattr(bi, "load_api_key", lambda: "fake-kie-key")
        monkeypatch.setattr(bi, "submit_task", submit)
        lines = []
        result = run_unit(unit_named("infographic/main", run_dir), run_dir,
                          write_line=lines.append)
        assert isinstance(result, unit_api.Failed), message
        submitting = [l for l in lines if l["event"] == "submitting"]
        assert len(submitting) == 1 and result.tag == submitting[0]["tag"], message
        assert result.ask == ask and result.hold == hold, message
        assert H.plain(result.reason), result.reason


def test_governor_failure_before_submitting_leaves_no_open_tag(tmp_path, monkeypatch):
    # U20-D1: the shared KIE turn is taken before `submitting` is sent, so a
    # governor failure never leaves a tag open for the next try to double-pay.
    run_dir = H.make_run(tmp_path)

    def no_turn(key, kind="workbook"):
        raise RuntimeError("counter busy")

    monkeypatch.setattr(extras, "_take_turn", no_turn)
    monkeypatch.setattr(bi, "load_api_key", lambda: "fake-kie-key")
    lines = []
    result = run_unit(unit_named("infographic/main", run_dir), run_dir,
                      write_line=lines.append)
    assert isinstance(result, unit_api.Failed)
    assert result.tag is None
    assert [l for l in lines if l["event"] == "submitting"] == []
