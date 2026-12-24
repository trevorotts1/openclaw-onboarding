"""U8-AT24 — a different model family checks than wrote, except the DeepSeek-key-only box.

02 R24 and the 02 R49 table: for every kind of box the checker's family differs from every
writer family the box uses. The one named exception is a box with a DeepSeek key and nothing
else; its receipt carries the exact plan-screen exception line.
"""
import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner import writer_client as wc  # noqa: E402


def _unit(kind, name="copy/slide-001"):
    return types.SimpleNamespace(lane="deck", name=name, kind=kind, needs=())


def _picks(box, live, tmp_path, mode="ultra"):
    client = H.make_client(box, live_models=live, counter_dir=tmp_path / "ctr", mode=mode)
    return client, client.picks()


BOXES = [
    ("both keys", H.box_both(), H.live_all()),
    ("OpenRouter only", H.box_openrouter_only(), {"openrouter": list(H.OPENROUTER_LIVE)}),
    ("claude-nine router", H.box_router(), {"router": list(H.ROUTER_LIVE)}),
    ("Ollama Cloud only", H.box_ollama(),
     {"ollama": [{"id": "deepseek-v4.1-flash", "size": 30}, {"id": "llama-3-70b", "size": 70},
                 {"id": "gemini-2.5-flash", "size": 20}, {"id": "gpt-4o-mini", "size": 10}]}),
]


def test_at24_every_boxes_checker_is_a_different_family_than_its_writers(tmp_path):
    for label, box, live in BOXES:
        client, picks = _picks(box, live, tmp_path / label.replace(" ", "_"))
        assert set(picks) == {"bulk", "next", "strong", "checker"}
        checker = picks["checker"]
        for role in ("bulk", "next", "strong"):
            writer = picks[role]
            assert writer.family, (label, role, writer)
            assert checker.family != writer.family, (
                f"{label}: checker {checker.model} ({checker.family}) equals {role} "
                f"{writer.model} ({writer.family})")
        # The same through the calls the runner makes: bulk/strong unit vs its check unit.
        for kind, name in (("bulk", "copy/slide-001"), ("strong", "plan/outline")):
            writer = client.pick(_unit(kind, name), 1)
            check = client.pick(_unit("check", "copy_check/slide-001"), 1)
            assert wc.family_of(check.model) != wc.family_of(writer.model), (label, kind)
        assert client.checker_exception() is None, f"{label} has a different-family checker"
        # The checker is never a free OpenRouter model.
        assert not checker.model.lower().endswith(":free"), (label, checker.model)


def test_at24_the_deepseek_key_only_box_uses_the_named_exception_and_receipt_line(tmp_path):
    client, picks = _picks(H.box_deepseek_only(), {"deepseek": list(H.DEEPSEEK_LIVE)},
                           tmp_path / "ds")
    bulk, strong, checker = picks["bulk"], picks["strong"], picks["checker"]
    assert wc.family_of(checker.model) == wc.family_of(bulk.model) == wc.family_of(strong.model)
    assert checker.model == "deepseek-v4.1-flash", "DeepSeek Direct second id checks when there is no other key"
    exception = client.checker_exception()
    assert exception is not None
    assert exception["same_family"] is True
    assert exception["receipt_line"] == "Add an OpenRouter key so a different model can check the work."
    assert exception["writer_model"] == "deepseek-flash"
    assert exception["checker_model"] == "deepseek-v4.1-flash"
    # A box with both keys never carries the exception line.
    both, _ = _picks(H.box_both(), H.live_all(), tmp_path / "both")
    assert both.checker_exception() is None


def test_at24_checker_order_is_the_spec_order_and_skips_free_models(tmp_path):
    live = {"deepseek": list(H.DEEPSEEK_LIVE), "openrouter": [
        "google/gemini-2.5-flash:free",
        "anthropic/claude-haiku-3",
        "openai/gpt-4o-mini",
        "google/gemini-2.5-flash",
        "deepseek/deepseek-v4.1-flash-1214",
    ]}
    client = H.make_client(H.box_both(), live_models=live, counter_dir=tmp_path / "ctr")
    picks = client.picks()
    assert picks["bulk"].model == "deepseek-flash"
    assert picks["next"].model == "deepseek/deepseek-v4.1-flash-1214"
    assert picks["checker"].model == "google/gemini-2.5-flash", "Gemini Flash family first, paid only"
    assert picks["checker"].family == "gemini"


def test_at24_checker_family_differs_from_bulk_at_every_rung(tmp_path):
    # U8-D1: a check unit must get the checker pick at rungs 1-4, never the rung-3
    # next writer or the rung-4 strong writer (both can share the bulk family).
    for label, box, live in (("both", H.box_both(), H.live_all()),
                             ("router", H.box_router(), {"router": list(H.ROUTER_LIVE)})):
        client, picks = _picks(box, live, tmp_path / label)
        bulk_family = wc.family_of(picks["bulk"].model)
        for rung in (1, 2, 3, 4):
            picked = client.pick(_unit("check", "copy_check/slide-001"), rung)
            assert picked is picks["checker"], (label, rung, picked)
            assert wc.family_of(picked.model) != bulk_family, (label, rung, picked.model)


def test_family_of_splits_the_families_the_checker_rule_names():
    assert wc.family_of("deepseek-flash") == "deepseek"
    assert wc.family_of("ds/deepseek-flash") == "deepseek"
    assert wc.family_of("deepseek/deepseek-v4.1-flash-1214") == "deepseek"
    assert wc.family_of("anthropic/claude-haiku-3") == "claude"
    assert wc.family_of("opus-chain") == "claude"
    assert wc.family_of("openai/gpt-4o-mini") == "openai"
    assert wc.family_of("google/gemini-2.5-flash") == "gemini"
    assert wc.family_of("llama-3-70b") == "meta"
