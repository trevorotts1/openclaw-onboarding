"""U8 repair (U28a-D1) — router second writer: DeepSeek Direct first, OpenRouter second (R49, P7).

The live router list mixes prefixes: `ollama/` DeepSeek flash ids can sit before `openrouter/`
ones. The second writer must still be the OpenRouter DeepSeek flash id, never an Ollama one.
When the list holds no OpenRouter DeepSeek flash id (neither the router `openrouter/` form nor
the bare OpenRouter id form R49 names), the pick is empty and the caller retries the `ds/` id.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner import writer_client as wc  # noqa: E402

MIXED = [
    "ollama/deepseek-v4.1-flash:1214",
    "ds/deepseek-flash",
    "ollama/deepseek-v4.1-flash",
    "openrouter/deepseek/deepseek-v4.1-flash-1214:free",
    "opus-chain",
    "openrouter/deepseek/deepseek-v4.1-flash-1214",
    "ollama/deepseek-v4.1-flash:1214",
    "anthropic/claude-sonnet-4",
    "google/gemini-2.5-flash",
]

NO_OPENROUTER = [
    "ds/deepseek-flash",
    "ollama/deepseek-v4.1-flash:1214",
    "opus-chain",
    "google/gemini-2.5-flash",
]

BARE_OPENROUTER_FORM = [
    "ollama/deepseek-v4.1-flash:1214",
    "ds/deepseek-flash",
    "deepseek/deepseek-v4.1-flash-1214",
    "opus-chain",
    "google/gemini-2.5-flash",
]


def test_router_second_writer_prefers_openrouter_deepseek_flash_over_ollama(tmp_path):
    assert wc._router_or_flash(MIXED) == "openrouter/deepseek/deepseek-v4.1-flash-1214"
    client = H.make_client(H.box_router(), live_models={"router": list(MIXED)},
                           counter_dir=tmp_path / "ctr")
    picks = client.picks()
    assert picks["bulk"].model.startswith("ds/")
    assert picks["next"].model == "openrouter/deepseek/deepseek-v4.1-flash-1214"
    assert picks["strong"].model == "opus-chain"


def test_router_second_writer_accepts_the_bare_openrouter_id_form_r49_names():
    assert wc._router_or_flash(BARE_OPENROUTER_FORM) == "deepseek/deepseek-v4.1-flash-1214"


def test_router_second_writer_is_empty_without_an_openrouter_deepseek_flash_id(tmp_path):
    assert wc._router_or_flash(NO_OPENROUTER) is None
    client = H.make_client(H.box_router(), live_models={"router": list(NO_OPENROUTER)},
                           counter_dir=tmp_path / "ctr")
    picks = client.picks()
    assert picks["bulk"].model.startswith("ds/")
    assert picks["next"].model == picks["bulk"].model, "caller retries the ds/ id, never Ollama"
