"""U2: the nine measuring calls, against a fake provider on this computer's own loopback.

No test here reaches a real provider: every address in the settings points at the fake.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parents[1] / "tools" / "measure_writers.py"
PACK = HERE.parent / "fixtures" / "u2-sample-pack.txt"
OPERATOR = "the-operator-box"
SECRET = "sk-fake-key-that-must-never-show"
NINE = [(p, level) for p in ("deepseek", "openrouter", "router") for level in ("low", "high", "max")]
ROW_FIELDS = ("provider", "level", "seconds_to_first_piece", "thinking_streamed",
              "seconds_to_first_answer_word", "total_seconds", "thinking_tokens",
              "answer_characters", "whole_answer", "largest_output_tokens", "cost_usd")


def delta(finish=None, usage=None, **fields):
    return {"choices": [{"delta": fields, "finish_reason": finish}], "usage": usage}


def good_answer(provider):
    """A thinking piece, the answer in two pieces, then the count, as each provider sends it."""
    thought = ({"reasoning_details": [{"type": "reasoning.text", "text": "hm"}]}
               if provider == "openrouter" else {"reasoning_content": "hm"})
    usage = {"prompt_tokens": 2500, "completion_tokens": 3000,
             "completion_tokens_details": {"reasoning_tokens": 1000}}
    if provider == "openrouter":
        usage["cost"] = 0.0021
    return [delta(role="assistant", content=""), delta(**thought), 0.05, delta(content="The room "),
            delta(content="is quiet."), delta(finish="stop", usage=usage)]


class Fake:
    """One little web server that plays all three providers and remembers what it was sent."""

    def __init__(self):
        self.seen, self.answers = [], {}
        self.lists = {
            "deepseek": [{"id": "flash-today", "max_output_tokens": 393216}],
            "openrouter": [{"id": "maker/flash-9:free", "top_provider": {"max_completion_tokens": 9}},
                           {"id": "maker/flash-9", "top_provider": {"max_completion_tokens": 65536}}],
            "router": [{"id": "ds/flash-today-old"}, {"id": "ds/flash-today"}],
        }
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_any(self):
                provider, path = self.path.strip("/").split("/", 1)
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                fake.seen.append((provider, path, body, self.headers.get("Authorization")))
                if path == "models":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(json.dumps({"data": fake.lists[provider]}).encode())
                    return
                level = body.get("reasoning_effort") or body["reasoning"]["effort"]
                answer = fake.answers.get((provider, level), good_answer(provider))
                if isinstance(answer, tuple):
                    self.send_response(answer[0])
                    self.end_headers()
                    self.wfile.write(answer[1].encode())
                    return
                self.send_response(200)
                self.end_headers()
                for step in answer:
                    if isinstance(step, float):
                        time.sleep(step)
                        continue
                    line = step if isinstance(step, str) else "data: " + json.dumps(step)
                    try:
                        self.wfile.write(line.encode() + b"\n\n")
                        self.wfile.flush()
                    except OSError:
                        return

            do_GET = do_POST = handle_any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def calls(self):
        """The paid ones only, as (provider, level, body)."""
        return [(p, b.get("reasoning_effort") or b["reasoning"]["effort"], b)
                for p, path, b, _ in self.seen if path == "chat/completions"]


@pytest.fixture
def fake():
    fake = Fake()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def settings(fake):
    settings = json.loads((HERE / "settings.example.json").read_text())
    settings.update(operator_box_id=OPERATOR, silence_limit_seconds=5)
    for provider, start in (("deepseek", "flash-today"), ("openrouter", "maker/flash"),
                            ("router", "ds/flash-today")):
        settings["providers"][provider].update(base_url=f"{fake.url}/{provider}",
                                               model_starts_with=start)
    return settings


@pytest.fixture
def tool(tmp_path, monkeypatch, settings):
    """The script on the operator box, writing its results in a throwaway folder."""
    spec = importlib.util.spec_from_file_location("measure_writers", SCRIPT)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    monkeypatch.setattr(tool, "RESULTS", tmp_path / "results" / "u2-writer-measure.json")
    monkeypatch.setattr(tool, "box_id", lambda: OPERATOR)
    monkeypatch.setenv("DEEPSEEK_API_KEY", SECRET)
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    monkeypatch.delenv("NINEROUTER_API_KEY", raising=False)

    def run():
        (tmp_path / "settings.json").write_text(json.dumps(settings))
        return tool.main(["--settings", str(tmp_path / "settings.json")])

    tool.run = run
    return tool


def rows(tool):
    saved = json.loads(tool.RESULTS.read_text())["rows"]
    return {(row["provider"], row["level"]): row for row in saved}


# --- U2-AT74 -----------------------------------------------------------------------------------

def test_at74_any_other_box_gets_the_exact_line_and_nothing_is_called(tmp_path, fake, settings):
    """The real program, as its own process: this computer is not the box the settings name."""
    settings["operator_box_id"] = "some-other-box"
    (tmp_path / "s.json").write_text(json.dumps(settings))
    env = {**os.environ, "DEEPSEEK_API_KEY": SECRET, "OPENROUTER_API_KEY": SECRET}
    for arguments in (["--settings", str(tmp_path / "s.json")], []):
        done = subprocess.run([sys.executable, "-B", str(SCRIPT), *arguments],
                              capture_output=True, text=True, env=env, timeout=60)
        assert done.stdout == "Proof runs only on the operator box.\n"
        assert done.returncode == 2
    assert fake.seen == []


def test_at74_a_computer_with_no_readable_id_is_never_the_operator_box(tool, fake, settings,
                                                                       monkeypatch, capsys):
    monkeypatch.setattr(tool, "box_id", lambda: "")
    settings["operator_box_id"] = ""
    assert tool.run() == 2
    assert capsys.readouterr().out == "Proof runs only on the operator box.\n"
    assert fake.seen == []


@pytest.mark.skipif(sys.platform != "darwin", reason="the operator box is a Mac")
def test_at74_a_macs_id_is_steady_and_is_not_the_hardware_id_itself():
    ids = {subprocess.run([sys.executable, "-B", str(SCRIPT), "--box-id"], capture_output=True,
                          text=True, timeout=60).stdout.strip() for _ in range(2)}
    assert len(ids) == 1 and re.fullmatch(r"[0-9a-f]{24}", ids.pop())


# --- U2-OWN ------------------------------------------------------------------------------------

def test_own_nine_rows_with_every_field(tool, fake):
    assert tool.run() == 0
    got = rows(tool)
    assert sorted(got) == sorted(NINE)
    assert [call[:2] for call in fake.calls()] == NINE
    for row in got.values():
        assert not [name for name in ROW_FIELDS if row.get(name) is None], row
        assert row["whole_answer"] is True and row["thinking_streamed"] is True
        assert row["thinking_tokens"] == 1000
        assert row["answer_characters"] == len("The room is quiet.")
        assert (row["seconds_to_first_piece"] + 0.04 < row["seconds_to_first_answer_word"]
                <= row["total_seconds"])


def test_own_largest_output_comes_from_the_live_list(tool):
    tool.run()
    got = rows(tool)
    assert got["deepseek", "low"]["largest_output_tokens"] == 393216
    assert got["openrouter", "low"]["largest_output_tokens"] == 65536
    # The router's own list left it out, so the list of the provider behind it is used, and named.
    assert got["router", "low"]["largest_output_tokens"] == 393216
    assert got["router", "low"]["largest_output_from"] == "deepseek list"


def test_own_every_request_has_thinking_on_streaming_room_and_the_pack(tool, fake, settings):
    tool.run()
    for provider, level, body in fake.calls():
        sent = {k: v for k, v in body.items() if k in tool.THINKING_KEYS}
        assert sent == ({"reasoning": {"effort": level}} if provider == "openrouter" else
                        {"thinking": {"type": "enabled"}, "reasoning_effort": level})
        assert body["stream"] is True and body["max_tokens"] == 64000
        assert body["messages"] == [{"role": "user", "content": PACK.read_text()}]
        assert body.get("provider") == (
            settings["providers"]["openrouter"]["provider_rule"] if provider == "openrouter" else None)
        expected_request = {k: v for k, v in body.items() if k != "messages"}
        expected_request["model"] = tool.model_kind(provider)
        assert rows(tool)[provider, level]["request"] == expected_request
        assert rows(tool)[provider, level]["model"] == tool.model_kind(provider)


@pytest.mark.parametrize("off", [
    {}, {"thinking": {"type": "disabled"}}, {"thinking": {"type": "disabled"}, "reasoning_effort": "high"},
    {"reasoning": {"effort": "none"}}, {"reasoning": {"effort": "high", "exclude": True}},
    {"reasoning": {"enabled": False}}, {"think": False},
    {"reasoning": {"effort": "high"}, "think": False}])
def test_own_a_request_without_thinking_on_cannot_leave(tool, fake, settings, off):
    with pytest.raises(ValueError):
        tool.send("deepseek", {"model": "flash-today", "messages": [], **off}, settings)
    assert fake.seen == []


def test_own_the_cost_guess_is_printed_before_the_first_call(tool, fake, monkeypatch, capsys):
    printed = []
    real = tool.send
    monkeypatch.setattr(tool, "send", lambda *a: (printed.append(capsys.readouterr().out), real(*a))[1])
    tool.run()
    guess = re.search(r"My cost guess is \$(\d+\.\d\d)\. The most it could cost is \$(\d+\.\d\d)\.",
                      printed[0])
    assert guess and 0 < float(guess[1]) < float(guess[2]) < 1
    saved = json.loads(tool.RESULTS.read_text())
    assert saved["cost_guesses"][0]["printed_at"] <= saved["rows"][0]["sent_at"]


def test_own_nothing_is_sent_past_the_money_limit(tool, fake, settings, capsys):
    settings["money_limit_usd"] = 0.10
    assert tool.run() == 2
    assert fake.calls() == [] and "I sent nothing" in capsys.readouterr().out


def test_own_cost_is_the_providers_figure_or_tokens_times_the_price_of_that_hour(tool, settings):
    usage = {"prompt_tokens": 1_000_000, "completion_tokens": 1_000_000, "cost": 0.5}
    wednesday = lambda hour: datetime(2026, 12, 23, hour, 30, tzinfo=timezone.utc)
    saturday = datetime(2026, 12, 26, 2, 30, tzinfo=timezone.utc)
    assert tool.cost_of("openrouter", settings, usage, wednesday(2)) == 0.5
    assert tool.cost_of("deepseek", settings, usage, wednesday(2)) == pytest.approx(1.50)
    assert tool.cost_of("deepseek", settings, usage, wednesday(4)) == pytest.approx(0.75)
    assert tool.cost_of("deepseek", settings, usage, saturday) == pytest.approx(0.75)
    assert tool.cost_of("router", settings, usage, wednesday(9)) == pytest.approx(1.50)
    cached = {**usage, "prompt_cache_hit_tokens": 1_000_000}
    assert tool.cost_of("deepseek", settings, cached, wednesday(12)) == pytest.approx(0.603)
    assert tool.cost_of("deepseek", settings, {}, wednesday(12)) is None


def test_own_saved_cost_never_holds_more_than_six_decimals(tool, settings):
    when = datetime(2026, 12, 23, 2, 30, tzinfo=timezone.utc)
    assert tool.cost_of("openrouter", settings, {"cost": 10898415 / 10**9}, when) == 0.010898
    assert tool.cost_of("openrouter", settings, {}, when) is None
    saved = (HERE.parents[1] / "results" / "u2-writer-measure.json").read_text()
    for figure in re.findall(r'"cost_usd": ([0-9.]+)', saved):
        assert len(figure.split(".", 1)[1]) <= 6, figure


def test_u2f2_saved_file_says_max_is_not_safe_for_bulk(tool):
    assert tool.run() == 0
    saved = json.loads(tool.RESULTS.read_text())
    assert saved["max_safe_for_bulk"] is False
    note = saved["max_safe_for_bulk_note"]
    assert "OpenRouter" in note and "whole answer" in note and "quarter" in note
    assert "high" in note and "owner" in note


def test_u2f2_repo_saved_file_says_max_is_not_safe_for_bulk():
    saved = json.loads((HERE.parents[1] / "results" / "u2-writer-measure.json").read_text())
    assert saved["max_safe_for_bulk"] is False
    assert saved["max_safe_for_bulk_note"] == (
        "OpenRouter's one max call did return the whole answer under a quarter of the "
        "room, bulk writing still stays at high, and only the owner's word changes that.")
    row = {(r["provider"], r["level"]): r for r in saved["rows"]}[("openrouter", "max")]
    assert row["whole_answer"] is True and row["thinking_tokens"] == 14118


def test_u2f3_saved_file_carries_no_model_id(tool, fake):
    assert tool.run() == 0
    text = tool.RESULTS.read_text()
    saved = json.loads(text)
    for row in saved["rows"]:
        assert row["model"] == tool.model_kind(row["provider"])
        assert row["request"]["model"] == row["model"]
    sent_models = {body["model"] for _, _, body in fake.calls()}
    assert sent_models and all(mid not in text for mid in sent_models)


def test_u2f3_repo_saved_file_carries_no_model_id():
    text = (HERE.parents[1] / "results" / "u2-writer-measure.json").read_text()
    for model_id in ("deepseek-flash", "deepseek/deepseek-v4.1-flash"):
        assert model_id not in text


def test_own_thinking_that_uses_all_the_room_is_not_a_whole_answer(tool, fake):
    fake.answers["deepseek", "max"] = [
        delta(reasoning_content="hm"), delta(finish="length", usage={
            "prompt_tokens": 2500, "completion_tokens": 64000,
            "completion_tokens_details": {"reasoning_tokens": 64000}})]
    assert tool.run() == 0
    row = rows(tool)["deepseek", "max"]
    assert row["whole_answer"] is False and row["answer_characters"] == 0
    assert row["thinking_streamed"] is True and row["thinking_tokens"] == 64000
    assert row["seconds_to_first_answer_word"] is None and row["cost_usd"] > 0


def test_own_a_router_that_drops_thinking_shows_it(tool, fake):
    fake.answers["router", "high"] = [delta(content="Words."), delta(
        finish="stop", usage={"prompt_tokens": 2500, "completion_tokens": 900})]
    assert tool.run() == 0
    row = rows(tool)["router", "high"]
    assert row["thinking_streamed"] is False and row["thinking_tokens"] is None
    assert row["whole_answer"] is True


def test_own_an_answer_cut_off_in_the_middle_keeps_its_row(tool, fake):
    fake.answers["deepseek", "low"] = [delta(content="The ro")]
    fake.answers["deepseek", "high"] = [delta(content="The"), {"error": {"message": "broke"}}]
    fake.answers["deepseek", "max"] = [delta(content="The"), "data: {not json"]
    assert tool.run() == 0
    for level in ("low", "high", "max"):
        assert rows(tool)["deepseek", level]["whole_answer"] is False
    assert "stopped in the middle" in rows(tool)["deepseek", "high"]["note"]
    assert "stopped before its end" in rows(tool)["deepseek", "max"]["note"]
    assert len(fake.calls()) == 9


def test_own_still_here_lines_do_not_count_as_life(tool, fake, settings):
    settings["silence_limit_seconds"] = 1
    fake.answers["deepseek", "low"] = [": keep-alive", 0.4] * 10 + good_answer("deepseek")
    assert tool.run() == 0
    row = rows(tool)["deepseek", "low"]
    assert row["seconds_to_first_piece"] is None and row["whole_answer"] is False
    assert 1 <= row["total_seconds"] < 3


# --- never paid for twice ----------------------------------------------------------------------

def test_a_second_start_sends_nothing(tool, fake):
    assert tool.run() == 0
    before, seen = tool.RESULTS.read_text(), len(fake.seen)
    assert tool.run() == 0
    assert len(fake.seen) == seen and tool.RESULTS.read_text() == before


def test_a_crash_keeps_what_was_paid_for_and_never_sends_the_lost_call_again(tool, fake,
                                                                              monkeypatch, capsys):
    real, count = tool.send, []

    def crash_on_the_fourth(*args):
        count.append(1)
        result = real(*args)
        if len(count) == 4:
            raise KeyboardInterrupt         # paid for, and gone before its row was filled in
        return result

    monkeypatch.setattr(tool, "send", crash_on_the_fourth)
    with pytest.raises(KeyboardInterrupt):
        tool.run()
    assert [row["state"] for row in rows(tool).values()] == ["done"] * 3 + ["sent"]

    monkeypatch.setattr(tool, "send", real)
    assert tool.run() == 1                  # nine rows, one of them not filled in: not finished
    assert [call[:2] for call in fake.calls()] == NINE
    assert "may have cost money" in capsys.readouterr().out


def test_a_call_that_was_turned_down_costs_nothing_and_is_sent_next_time(tool, fake, capsys):
    fake.answers["openrouter", "max"] = (400, f"this model has no max {SECRET}")
    fake.answers["router", "low"] = (401, "your key ****show is not allowed")
    assert tool.run() == 1
    assert len(rows(tool)) == 7
    saved = tool.RESULTS.read_text()
    assert "this model has no max" in saved and SECRET not in saved and "****show" not in saved
    fake.answers.clear()
    del fake.seen[:]
    assert tool.run() == 0
    assert [call[:2] for call in fake.calls()] == [("openrouter", "max"), ("router", "low")]


def test_a_failure_after_the_call_was_taken_is_not_sent_again(tool, fake):
    fake.answers["deepseek", "low"] = (500, "oops")
    assert tool.run() == 0
    assert rows(tool)["deepseek", "low"]["whole_answer"] is False
    tool.run()
    assert len(fake.calls()) == 9


def test_two_windows_at_once_do_not_both_send(tool, fake, capsys):
    tool.RESULTS.parent.mkdir(parents=True)
    folder = os.open(tool.RESULTS.parent, os.O_RDONLY)
    try:
        tool.fcntl.flock(folder, tool.fcntl.LOCK_EX)
        assert tool.run() == 2
    finally:
        os.close(folder)
    assert fake.seen == [] and "already running" in capsys.readouterr().out


# --- nothing is sent when something is missing ---------------------------------------------------

@pytest.mark.parametrize("break_it, words", [
    (lambda t, f, s, m: m.delenv("DEEPSEEK_API_KEY"), "no key for DeepSeek Direct"),
    (lambda t, f, s, m: m.setenv("OPENROUTER_API_KEY", " "), "no key for OpenRouter"),
    (lambda t, f, s, m: f.lists.update(router=[{"id": "something-else"}]), "no longer lists"),
    (lambda t, f, s, m: s["providers"]["router"].update(base_url="http://127.0.0.1:9"),
     "could not read the list"),
    (lambda t, f, s, m: s["providers"]["deepseek"]["price_usd_per_million"].pop("peak"), "missing the line"),
    (lambda t, f, s, m: s.pop("output_room_tokens"), "missing the line"),
    (lambda t, f, s, m: (t.RESULTS.parent.mkdir(parents=True), t.RESULTS.write_text("{half")),
     "already paid for"),
])
def test_nothing_is_sent_and_the_line_says_what_to_do(tool, fake, settings, monkeypatch, capsys,
                                                      break_it, words):
    break_it(tool, fake, settings, monkeypatch)
    assert tool.run() == 2
    assert fake.calls() == []
    said = capsys.readouterr().out
    assert words in said and "I sent nothing" in said
    assert not re.search(r"Traceback|https?:|\b[45]\d\d\b|/\w+/", said)


def test_no_key_reaches_the_screen_or_the_results(tool, fake, capfd):
    tool.run()
    said = capfd.readouterr()
    assert SECRET not in said.out + said.err + tool.RESULTS.read_text()
    assert {auth for p, *_, auth in fake.seen if p != "router"} == {f"Bearer {SECRET}"}
    assert {auth for p, *_, auth in fake.seen if p == "router"} == {None}


# --- spec R61, and the sample pack ---------------------------------------------------------------

def test_no_model_name_limit_or_price_is_typed_in_the_script(settings):
    code = SCRIPT.read_text()
    example = json.loads((HERE / "settings.example.json").read_text())
    names = [p["model_starts_with"] for p in example["providers"].values()]
    numbers = ["64000", "64_000", "384", "393216", "2500", "0.15", "0.003", "0.6", "0.3", "1.2", "0.006"]
    assert not [x for x in names if x in code]
    assert not [n for n in numbers if re.search(rf"(?<![\d.]){re.escape(n)}0*(?!\d)", code)]


def test_the_list_decides_the_model_name(tool, fake):
    """The spec's own test for R61: give the live list a new name and the run uses it."""
    fake.lists["openrouter"] = [{"id": "maker/flash-10-new", "top_provider": {}}]
    tool.run()
    assert {body["model"] for p, _, body in fake.calls() if p == "openrouter"} == {"maker/flash-10-new"}
    assert {body["model"] for p, _, body in fake.calls() if p == "router"} == {"ds/flash-today"}


def test_the_pack_is_ten_thousand_characters_and_names_nobody():
    pack = PACK.read_text(encoding="utf-8")
    assert len(pack) == 10_000
    assert "Department First, or Back on Your Plate?" in pack       # the archived run's own slide
    assert not re.search(r"https?:|www\.|@|\{\{|\\|~/|/\w+/|\.(md|json|txt|py)\b|\b[0-9a-f]{8}-", pack)
