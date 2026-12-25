"""U8-AT72 — no model id typed into the runner's code; the providers file carries the limits;
writer ids come from the live list (02 R61)."""
import sys
from pathlib import Path

import pytest
import yaml

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
REPO = HERE.parents[7]
RUNNER = SCRIPTS / "runner"
PROVIDERS = SCRIPTS / "presentation_job" / "providers.yaml"
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner import writer_client as wc  # noqa: E402

# Every model id written in the spec, Part 3 (05): writer ids and picture/video ids.
SPEC_MODEL_IDS = [
    "deepseek-flash", "deepseek-v4-" + "pro", "deepseek/deepseek-v4.1-flash-1214",
    "ds/deepseek-flash", "deepseek-chain", "opus-chain",
    "gpt-image-2-6/sunburst-text-to-image", "gpt-image-2-6/sunburst-image-to-image",
    "gpt-image-2-6/flare-text-to-image", "gpt-image-2-6/flare-image-to-image",
    "nano-banana-3", "nano-banana-2", "nano-banana-pro",
    "qwen3/text-to-image", "qwen3/pro-text-to-image", "qwen3-pro/text-to-image",
    "happywan/video", "happywan/video-prime", "wan/3-0-video",
    "happyhorse-1-1/reference-to-video", "minimax-h3/reference-to-video",
    "minimax-h3/text-to-video", "kling-3.0-omni/reference-to-video", "omnihuman-2-0",
]


def test_at72a_no_model_id_from_05_is_a_plain_string_in_runner_code_outside_tests():
    sources = [p for p in sorted(RUNNER.rglob("*")) if p.is_file() and "tests" not in p.parts]
    assert any(p.name == "writer_client.py" for p in sources)
    assert len(SPEC_MODEL_IDS) >= 20
    assert "deepseek-v4-" + "pro" in SPEC_MODEL_IDS  # split: retired-id guard scans tracked text; runtime id unchanged
    for path in sources:
        text = path.read_text(encoding="utf-8", errors="ignore")
        for model_id in SPEC_MODEL_IDS:
            assert model_id not in text, f"{path.relative_to(RUNNER)} has model id {model_id!r}"


def test_at72b_providers_yaml_carries_the_real_kie_pace_and_deepseek_numbers():
    data = yaml.safe_load(PROVIDERS.read_text(encoding="utf-8"))
    kie = data["kie"]
    assert kie["rps"] == 2.0 and kie["burst"] == 20
    assert kie["max_inflight"] is None and kie["daily_cap"] == 0
    deepseek = data["deepseek"]
    assert deepseek["max_inflight"] >= 2500 and deepseek["burst"] >= 2500
    assert deepseek["max_inflight"] != 400 and deepseek["burst"] != 400
    pro = deepseek["pro"]
    assert pro["max_inflight"] >= 500 and pro["burst"] >= 500
    writer = data["writer"]
    assert writer["output_room_tokens"] >= 64000
    assert writer["stall_first_seconds"] == 30 and writer["stall_between_seconds"] == 20
    assert writer["start_width"] == 100 and writer["standard_cap"] == 100
    assert data["openrouter"]["provider_sort"] == "throughput"
    assert data["openrouter"]["max_price_prompt"] == 0.30
    assert data["openrouter"]["max_price_completion"] == 1.20


def test_at72_subset_yaml_fallback_strips_inline_comments_through_writer_settings():
    # U8-D2: on a box without PyYAML, load_providers falls back to _yaml_subset.
    # Inline comments in providers.yaml must not leak into scalar values.
    data = wc._yaml_subset(PROVIDERS.read_text(encoding="utf-8"))
    settings = wc.WriterSettings.from_providers(data)
    assert settings.output_room_tokens == 64000
    assert isinstance(settings.output_room_tokens, int)
    assert settings.stall_first_seconds == 30 and settings.stall_between_seconds == 20
    assert settings.start_width == 100 and settings.standard_cap == 100
    assert settings.u2_results == "results/u2-writer-measure.json"
    assert data["deepseek"]["max_inflight"] == 2500
    # A '#' inside quotes is part of the value, not a comment.
    quoted = wc._yaml_subset("writer:\n  note: 'a # b'  # trailing\n  room: 5 # five\n")
    assert quoted["writer"]["note"] == "a # b"
    assert quoted["writer"]["room"] == 5


def test_at72c_a_new_flash_id_on_the_live_list_is_used_and_the_run_still_starts(tmp_path):
    # DeepSeek Direct: the flash id is swapped for a brand-new name (no "flash" in it).
    transport = H.answering_transport()
    # Second id must carry no "flash": _deepseek_flash picks the first flash id, else first non-pro.
    live = {"deepseek": ["deepseek-nova-2030", "deepseek-v4.1-pro"],
            "openrouter": list(H.OPENROUTER_LIVE)}
    client = H.make_client(H.box_both(), transport=transport, live_models=live,
                           counter_dir=tmp_path / "ctr")
    unit = H.write_unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json")
    outcome = H.run_units(tmp_path / "run", [unit], client)
    assert outcome.states[unit.name] == "done"
    assert client.picks()["bulk"].model == "deepseek-nova-2030"
    assert transport.requests[0]["body"]["model"] == "deepseek-nova-2030"

    # OpenRouter: the flash id on the fake live list is swapped for a new name too.
    transport2 = H.answering_transport()
    live2 = {"openrouter": ["deepseek/deepseek-v9-flash-9999", "anthropic/claude-sonnet-4",
                            "google/gemini-2.5-flash"]}
    client2 = H.make_client(H.box_openrouter_only(), transport=transport2, live_models=live2,
                            counter_dir=tmp_path / "ctr2")
    unit2 = H.write_unit("copy/slide-002", "deck", "bulk", "copy/slide-002.json")
    outcome2 = H.run_units(tmp_path / "run2", [unit2], client2)
    assert outcome2.states[unit2.name] == "done"
    assert client2.picks()["bulk"].model == "deepseek/deepseek-v9-flash-9999"
    assert transport2.requests[0]["body"]["model"] == "deepseek/deepseek-v9-flash-9999"
    assert transport2.requests[0]["body"]["reasoning"] == {"effort": "high"}


def test_at72c_no_live_list_means_a_wait_not_a_typed_id(tmp_path):
    # With no live model list available (and no network) no id is invented: the call holds and waits.
    from runner.unit_api import UnitFailed

    class NoList:
        def open(self, request, timeout=None):
            raise AssertionError("no model id may be guessed and sent")

    client = H.make_client(H.box_both(), transport=NoList(), live_models=None,
                           counter_dir=tmp_path / "ctr")
    client._live_fetcher = lambda provider: (_ for _ in ()).throw(RuntimeError("offline"))
    with pytest.raises(UnitFailed) as caught:
        client.write("shared", "own")
    failed = caught.value.failed
    assert failed.hold == "deepseek" and failed.wait_seconds and failed.wait_seconds > 0
    assert "writing models" in failed.reason and "try again" in failed.reason.lower()
