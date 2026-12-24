"""The recorded mode reaches the writer client through the Claude door's main().

doors/claude.py main() builds its client through claude_nine_client() /
claude_code_client(). The mode must be found exactly as runner.main() finds
it (RUN.json `mode` first, else PRESENTATION_MODE; runner._recorded_mode)
and mapped in the one place (writer_client.writer_mode): Standard and
Saver in their own mode, Economy as Saver, unknown refused in plain
words with nothing started and nothing spent.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import fakes as F  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.doors import claude  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402

ROUTER = "http://127.0.0.1:20128/v1"


class _DoneRunner:
    def run(self):
        return {"state": "done"}


def _setup(tmp_path, monkeypatch, recorded=None, env_mode=None, host="claude-nine"):
    run_dir = tmp_path / "run"
    RunFolder.create(run_dir, run="run-1", title="Test run", asked=["deck"], mode=recorded)
    made = {"builder_kwargs": [], "runner_client": None}

    def fake_nine(base, **kwargs):
        made["builder_kwargs"].append(kwargs)
        client = wc.WriterClient(
            box=wc.Box(kind="claude-nine", router_base=base, ollama_model="fake-ollama-1"),
            live_models={"router": list(F.ROUTER_LIVE), "ollama": ["fake-ollama-1"]},
            transport=F.FakeTransport(), counter_dir=str(tmp_path / "counter"),
            mode=kwargs.get("mode", "ultra"))
        made["client"] = client
        return client

    def fake_code(**kwargs):
        made["builder_kwargs"].append(kwargs)
        client = wc.WriterClient(
            box=wc.Box(kind="claude-code", deepseek_key="fake-test-key",
                       deepseek_base="http://127.0.0.1:9/v1"),
            live_models={"deepseek": list(F.DEEPSEEK_LIVE)},
            transport=F.FakeTransport(), counter_dir=str(tmp_path / "counter"),
            mode=kwargs.get("mode", "ultra"))
        made["client"] = client
        return client

    def fake_build(run_dir_arg, client, **kwargs):
        made["runner_client"] = client
        return _DoneRunner()

    monkeypatch.setattr(claude, "claude_nine_client", fake_nine)
    monkeypatch.setattr(claude, "claude_code_client", fake_code)
    monkeypatch.setattr(claude, "build_runner", fake_build)
    monkeypatch.setattr(claude, "open_slow_provider", lambda *a, **k: None)
    if env_mode is None:
        monkeypatch.delenv("PRESENTATION_MODE", raising=False)
    else:
        monkeypatch.setenv("PRESENTATION_MODE", env_mode)
    return run_dir, made


def _main(run_dir, host="claude-nine"):
    argv = ["--run-dir", str(run_dir), "--host", host]
    if host == "claude-nine":
        argv += ["--router", ROUTER]
    return claude.main(argv)


@pytest.mark.parametrize("recorded,want", [
    ("Standard", "standard"),
    ("Saver", "saver"),
    ("economy", "saver"),
    ("Economy", "saver"),
])
def test_recorded_mode_reaches_the_claude_nine_client(tmp_path, monkeypatch, recorded, want):
    run_dir, made = _setup(tmp_path, monkeypatch, recorded=recorded)
    assert _main(run_dir) == 0
    assert made["builder_kwargs"][-1].get("mode") == want
    assert made["client"].mode == want
    assert made["runner_client"] is made["client"]
    if want == "saver":
        assert made["client"].picks()["bulk"].provider == "ollama"
        assert made["client"].room(0) <= made["client"].providers["ollama"]["max_inflight"]


def test_saver_reaches_the_claude_code_client(tmp_path, monkeypatch):
    run_dir, made = _setup(tmp_path, monkeypatch, recorded="Saver", host="claude-code")
    assert _main(run_dir, host="claude-code") == 0
    assert made["builder_kwargs"][-1].get("mode") == "saver"
    assert made["client"].mode == "saver"
    assert made["runner_client"] is made["client"]


def test_mode_setting_reaches_the_client_when_run_records_none(tmp_path, monkeypatch):
    run_dir, made = _setup(tmp_path, monkeypatch, recorded=None, env_mode="standard")
    assert _main(run_dir) == 0
    assert made["client"].mode == "standard"


def test_unknown_recorded_mode_is_refused_and_nothing_starts(tmp_path, monkeypatch, capsys):
    run_dir, made = _setup(tmp_path, monkeypatch, recorded="Turbo")
    assert _main(run_dir) != 0
    assert made["builder_kwargs"] == []  # no writer client built: nothing can be charged
    assert made["runner_client"] is None
    said = capsys.readouterr()
    assert "Turbo" in said.err and "Nothing was started" in said.err
    assert F.run_state(run_dir) == "asking"
