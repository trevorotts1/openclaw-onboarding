"""U48: the test_decks_go producer (tools/test_decks_go.py) offline. No network, no paid call."""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
SCRIPT = HERE.parents[1] / "tools" / "test_decks_go.py"

sys.path[:0] = [str(SCRIPTS), str(HERE)]

from runner import decisions as decisions_module  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402

def load_tool():
    spec = importlib.util.spec_from_file_location("test_decks_go", SCRIPT)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool

def make_run(root):
    RunFolder.create(root, run="run-1", title="Six test decks")
    return root

def test_test_decks_go_opens_once_person_only_with_the_price_in_the_question(tmp_path):
    tool = load_tool()
    root = make_run(tmp_path / "run")
    rec = tool.open_test_decks_go(root, 0.09635)
    assert rec["id"] == "test_decks_go" and rec["unit"] == "run" and rec["state"] == "open"
    assert rec["person_only"] is True and rec["auto_pick_after_seconds"] is None
    assert rec["recommended"] == "A"
    assert [c["label"] for c in rec["choices"]] == ["Go", "Not yet"]
    assert rec["question"].startswith("The six test decks will cost about $")
    assert rec["question"].endswith(". Go?")

def test_second_call_opens_nothing_new_and_the_timer_never_answers_it(tmp_path):
    tool = load_tool()
    root = make_run(tmp_path / "run")
    first = tool.open_test_decks_go(root, 0.09635)
    second = tool.open_test_decks_go(root, 0.09635)
    assert second["opened_at"] == first["opened_at"]
    book = decisions_module.Decisions(root)
    assert book.get("test_decks_go", "run")["state"] == "open"
    assert decisions_module.timer_may_answer(first) is False
