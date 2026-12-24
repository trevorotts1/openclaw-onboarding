"""The person's recorded mode reaches the writer through the real start command.

runner.main() is the program engine_switch and the watchdog spawn. The mode it
hands to WriterClient.detect() must come from where the run records the choice
(RUN.json `mode`, else the PRESENTATION_MODE setting the launcher/door passed),
mapped in one place in writer_client.py. Unknown values are refused in plain
words and nothing starts; no recorded choice gets the spec default (ultra).
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from helpers import events, run_state  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.runner import main  # noqa: E402

TINY_LANE = '''
from runner.unit_api import Unit


def _work(given):
    answer = given.writer.write("You write one slide.", "Slide one")
    return given.save(answer.text)


def units(run_dir, asked):
    if "deck" not in (asked or ()):
        return []
    return [Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json", _work)]
'''


class _Stream(wc.Stream):
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def read(self, timeout):
        return self.chunks.pop(0) if self.chunks else wc._END


class _Transport:
    def open(self, request, timeout=None):
        return _Stream([{"choices": [{"delta": {"content": "hello slide one"},
                                       "finish_reason": "stop"}]}])


def _setup(tmp_path, monkeypatch, recorded=None, env_mode=None):
    run_dir = tmp_path / "run"
    RunFolder.create(run_dir, run="run-1", title="Test run", asked=["deck"], mode=recorded)
    lanes = tmp_path / "lanes"
    lanes.mkdir()
    (lanes / "tiny_lane.py").write_text(TINY_LANE)
    made = {}

    def fake_detect(cls, **kwargs):
        client = wc.WriterClient(
            box=wc.Box(kind="openclaw", deepseek_key="fake-test-key",
                       deepseek_base="http://127.0.0.1:9/v1",
                       ollama_key="fake-test-key", ollama_base="http://127.0.0.1:9",
                       ollama_model="fake-ollama-1"),
            live_models={"deepseek": ["fake-flash-1", "fake-pro-1"],
                         "ollama": ["fake-ollama-1"]},
            transport=_Transport(), counter_dir=str(tmp_path / "counter"),
            mode=kwargs.get("mode", "ultra"))
        made["client"] = client
        made["kwargs"] = kwargs
        return client

    monkeypatch.setattr(wc.WriterClient, "detect", classmethod(fake_detect))
    if env_mode is None:
        monkeypatch.delenv("PRESENTATION_MODE", raising=False)
    else:
        monkeypatch.setenv("PRESENTATION_MODE", env_mode)
    return run_dir, lanes, made


def _run_main(run_dir, lanes):
    return main(["--run-dir", str(run_dir), "--lanes-dir", str(lanes)])


def test_recorded_standard_reaches_the_writer(tmp_path, monkeypatch):
    run_dir, lanes, made = _setup(tmp_path, monkeypatch, recorded="Standard")
    assert _run_main(run_dir, lanes) == 0
    assert made["client"].mode == "standard"
    assert run_state(run_dir) == "done"
    assert events(run_dir, "submitting", "copy/slide-001")


def test_recorded_saver_reaches_the_writer(tmp_path, monkeypatch):
    run_dir, lanes, made = _setup(tmp_path, monkeypatch, recorded="Saver")
    assert _run_main(run_dir, lanes) == 0
    assert made["client"].mode == "saver"
    assert run_state(run_dir) == "done"


def test_recorded_economy_reaches_the_writer_as_standard(tmp_path, monkeypatch):
    # A run recorded as Economy (the plan screen's "Saver" label value) runs
    # as writer Standard: DeepSeek flash bulk pick, at most 100 at once.
    # Never Saver (Ollama-only, width 3) and never Ultra.
    run_dir, lanes, made = _setup(tmp_path, monkeypatch, recorded="economy")
    assert _run_main(run_dir, lanes) == 0
    assert made["client"].mode == "standard"
    assert made["client"].picks()["bulk"].provider == "deepseek"
    assert "flash" in made["client"].picks()["bulk"].model
    assert made["client"].settings.standard_cap == 100
    assert run_state(run_dir) == "done"
    assert events(run_dir, "submitting", "copy/slide-001")


def test_mode_setting_reaches_the_writer_when_run_records_none(tmp_path, monkeypatch):
    run_dir, lanes, made = _setup(tmp_path, monkeypatch, recorded=None, env_mode="standard")
    assert _run_main(run_dir, lanes) == 0
    assert made["client"].mode == "standard"


def test_no_recorded_choice_gets_the_default(tmp_path, monkeypatch):
    run_dir, lanes, made = _setup(tmp_path, monkeypatch)
    assert _run_main(run_dir, lanes) == 0
    assert made["client"].mode == "ultra"
    assert json.loads((run_dir / "RUN.json").read_text())["mode"] is None


def test_unknown_recorded_mode_is_refused_and_nothing_starts(tmp_path, monkeypatch, capsys):
    run_dir, lanes, made = _setup(tmp_path, monkeypatch, recorded="Turbo")
    assert _run_main(run_dir, lanes) != 0
    assert "client" not in made  # no writer was built, so nothing can be charged as ultra
    said = capsys.readouterr().err
    assert "Turbo" in said and "Nothing was started" in said
    assert run_state(run_dir) == "asking"
    assert events(run_dir, "done", "copy/slide-001") == []
