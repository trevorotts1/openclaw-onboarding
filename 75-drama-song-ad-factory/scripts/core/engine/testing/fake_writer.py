"""fake_writer.py - a pretend writing model for tests. No model is called and nothing is spent.

    with FakeWriter(seconds=4) as writer:            # every call takes 4 seconds
        writer.on("clip-03", text="too long", times=1)
        ... point a writer road at writer.url + "/v1" ...
        assert len(writer.calls) == 100

It speaks the chat-completions shape every road uses, streamed or not, thinking first and then
the words. `writer.calls` keeps every request whole; `writer.most_open` is the most calls that
were open at one moment; `writer.models` is what its model list says; `writer.words` makes the
usual answer.

What a rule can plant, `on(text in the request, times=how often, for_s=how long, ...)`:
    text="..."      answer with these words
    busy=True       answer 429, with a Retry-After header (wait_s, 2 unless said)
    empty=True      think and write nothing (the room ran out)
    cut=True        stop half way through the words (the room ran out)
    seconds=30      this call takes this long before it says anything
    stall=30        go quiet for this long between the thinking and the words
For the whole service: writer.down = True (503 on everything).
"""
from __future__ import annotations

import json
import time

from .fake_kie import FakeService


class FakeWriter(FakeService):
    def __init__(self, clock=time.time, seconds=0.0):
        super().__init__(clock)
        self.seconds = seconds
        self.calls = []                            # every request: at, model, body
        self.models = [{"id": name, "context_length": 1000000, "max_output_tokens": 64000}
                       for name in ("fake-writer", "fake-checker")]

    def words(self, body):
        """The usual answer: the first line it was asked, handed back."""
        return "Fake words for: %s" % str(body["messages"][-1]["content"]).split("\n")[0]

    def answer(self, method, path, raw):
        if path.endswith("/models"):
            return 200, {"object": "list", "data": self.models}
        if not path.endswith("/chat/completions"):
            return 404, {"error": {"code": 404, "message": "no such page"}}
        body = json.loads(raw)
        with self.lock:
            do = self.rule(json.dumps(body))
            self.calls.append({"at": self.clock(), "model": body.get("model"), "body": body})
        if do.get("busy"):
            return (429, {"error": {"code": 429, "message": "Too many requests"}},
                    ("Retry-After", str(do.get("wait_s", 2))))
        time.sleep(do.get("seconds", self.seconds))
        text = "" if do.get("empty") else do.get("text") or self.words(body)
        if do.get("cut"):
            text = text[:len(text) // 2]
        end = "length" if do.get("empty") or do.get("cut") else "stop"
        thinking = {"reasoning_content": "Thinking.", "reasoning": "Thinking."}
        if body.get("stream"):
            return 200, self._stream(body, do, thinking, text, end)
        return 200, {"object": "chat.completion", "model": body.get("model"),
                     "choices": [{"index": 0, "finish_reason": end, "message": dict(
                         thinking, role="assistant", content=text)}]}

    def _stream(self, body, do, thinking, text, end):
        def chunk(delta, finish=None):
            return ("data: %s\n\n" % json.dumps({
                "object": "chat.completion.chunk", "model": body.get("model"),
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})).encode()

        yield chunk(dict(thinking, role="assistant"))
        time.sleep(do.get("stall", 0))
        for at in range(0, len(text), 40):
            yield chunk({"content": text[at:at + 40]})
        yield chunk({}, end)
        yield b"data: [DONE]\n\n"
