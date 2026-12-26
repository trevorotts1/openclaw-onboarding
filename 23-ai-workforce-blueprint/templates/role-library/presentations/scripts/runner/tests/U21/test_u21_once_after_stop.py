"""U21: a send that lands while the runner is stopping is written down by the sender and never sent twice."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from u21_harness import Outside, Run, deliver, install_tools


def test_a_stop_while_a_file_is_on_its_way_to_chat_never_sends_it_twice(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    started = tmp_path / "chat-started"
    tools = Path(tmp_path) / "tools" / "openclaw"
    tools.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys, time\n"
        "from pathlib import Path\n"
        "Path(os.environ['U21_CHAT_LOG'] + '.started').write_text('1')\n"
        "time.sleep(1.5)\n"
        "with open(os.environ['U21_CHAT_LOG'], 'a') as log: log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "print(json.dumps({'payload': {'message_id': 'msg-77'}}))\n", encoding="utf-8")
    tools.chmod(0o755)
    real_chat = deliver.send_to_chat
    outside = Outside(tmp_path, monkeypatch)
    monkeypatch.setattr(deliver, "send_to_chat", real_chat)     # the real gateway sender, with the slow fake behind it
    monkeypatch.setenv("PRESENTATION_CHAT_TARGET", "222")
    run = Run(tmp_path, ("infographic",)).start()
    chat_log = tmp_path / "chat.log"
    run.wait(lambda: (tmp_path / "chat.log.started").exists(), 60)
    run.stop()                                   # the stop arrives while the gateway call is still in flight
    sent_log = run.dir / "delivery" / ".sent-infographic.json"
    end = time.monotonic() + 30
    while time.monotonic() < end and not (sent_log.exists() and '"chat"' in sent_log.read_text()):
        time.sleep(0.05)
    assert sent_log.exists() and '"chat"' in sent_log.read_text(), "the sender wrote its sent line"
    run.start().finish()
    lines = [line for line in chat_log.read_text().splitlines() if line.strip()]
    assert len(lines) == 1, lines
    assert "infographic.png" in lines[0] and outside.pages[-1]["state"] == "done"


def test_a_runner_killed_during_a_chat_send_never_sends_the_file_twice(tmp_path, monkeypatch):
    """The runner process dies hard while a chat send is in flight: the send child lives on in its own
    session, the restarted runner waits for it and honors its sent line instead of sending again."""
    install_tools(tmp_path, monkeypatch)
    tools = Path(tmp_path) / "tools" / "openclaw"
    tools.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys, time\n"
        "from pathlib import Path\n"
        "Path(os.environ['U21_CHAT_LOG'] + '.started').write_text('1')\n"
        "time.sleep(float(os.environ.get('U21_CHAT_SLEEP', '5')))\n"
        "with open(os.environ['U21_CHAT_LOG'], 'a') as log: log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "print(json.dumps({'payload': {'message_id': 'msg-77'}}))\n", encoding="utf-8")
    tools.chmod(0o755)
    chat_log = tmp_path / "chat.log"
    child = Path(__file__).resolve().parent / "send_kill_child.py"
    env = dict(os.environ, U21_CHAT_LOG=str(chat_log), U21_CHAT_SLEEP="5", PRESENTATION_CHAT_TARGET="222")
    first = subprocess.Popen([sys.executable, str(child), str(tmp_path), "fresh"], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        end = time.monotonic() + 60
        while not Path(str(chat_log) + ".started").exists():
            assert first.poll() is None, "the first runner stopped before its chat send started"
            assert time.monotonic() < end, "the first runner never started its chat send"
            time.sleep(0.02)
        os.kill(first.pid, signal.SIGKILL)          # the runner dies hard; its send child keeps going
        first.wait(timeout=10)
        second = subprocess.run([sys.executable, str(child), str(tmp_path), "resume"], env=env,
                                capture_output=True, text=True, timeout=90)
        assert second.returncode == 0, (second.stdout, second.stderr)
    finally:
        if first.poll() is None:
            first.kill()
            first.wait()
    lines = [line for line in chat_log.read_text().splitlines() if line.strip()]
    assert len(lines) == 1, lines
    assert "infographic.png" in lines[0]
    state = json.loads((tmp_path / "run" / "RUN.json").read_text())["state"]
    assert state == "done", state


def test_the_library_child_writes_the_sent_line_itself(tmp_path, monkeypatch):
    import ghl_media
    run = Run(tmp_path, ("infographic",))
    file = run.dir / "extras" / "infographic.png"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    monkeypatch.setattr(ghl_media, "resolve_location_pit", lambda: "a pretend token")
    monkeypatch.setattr(ghl_media, "resolve_location_id", lambda: "place-1")
    monkeypatch.setattr(ghl_media._canon, "upload_media",
                        lambda path, place, name, pit, **k: {"fileId": "file-9", "url": "https://files.test/9"})
    out = deliver._upload(str(run.dir), str(file), "The Quiet Habit: Infographic.png", "infographic")
    assert out == ["file-9", "https://files.test/9"]
    sent = json.loads((run.dir / "delivery" / ".sent-infographic.json").read_text())["sent"]
    assert [(s["to"], s["file"], s["id"], s["url"]) for s in sent] == [
        ("media_library", "extras/infographic.png", "file-9", "https://files.test/9")]
    assert sent[0]["mark"] == deliver._sha(file)
