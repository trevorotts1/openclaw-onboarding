"""A pretend box for the U45 tests: the real interview_helpers and writer client, a fake writing service.

    python3 fake_box.py '{"worker_url": ..., "token": ..., "notes_dir": ..., "price": 0.1 or null}'

Runs one refresh() against a worker on this computer's own loopback and prints what happened.
No network beyond that, no key, no paid call.
"""
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
PRES = SCRIPTS.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import interview_helpers as helpers  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


u8 = load("u8_harness", HERE.parent / "U8" / "harness.py")

PAINS = ["Every night ends in a mess", "There is no time to plan", "Resting feels like failing"]
STEPS = ["Set one clear goal", "Build one simple habit", "Check it each week"]
TITLES = ["A Calm Home by Sunday", "The Tidy House Turnaround", "Less Mess, More Us"]
NAMES = ["The Calm Home Method", "The Quiet House Plan", "The Tidy Turnaround"]
OFFER = {"schema": "client-intake-answers/v1", "to_confirm": [], "answers": {
    "offer_name": {"value": "The Momentum Method", "status": "provided", "source": "client"},
    "price": {"value": {"amount_minor": 49700, "currency": "USD"}, "status": "provided", "source": "client"},
    "deliverables": {"value": ["The course", "Weekly calls"], "status": "provided", "source": "client"},
    "brand_colors": {"value": ["navy", "gold"], "status": "provided", "source": "client"}}}
COMPANY = {"slug": "acme", "name": "Acme", "ownerContext": {"bestCustomer": "Busy parents, 30 to 50"}}


def answer_for(body):
    """The fake writing service: it reads the task the same way a real one would."""
    task = body["messages"][-1]["content"]
    for words, items in (("worries", PAINS), ("steps or secrets", STEPS), ("titles", TITLES), ("names", NAMES)):
        if words in task.splitlines()[0]:
            return "```json\n" + json.dumps({"items": ["%d. %s" % (i, t) for i, t in enumerate(items, 1)]}) + "\n```"
    raise AssertionError("a task nobody asked for")


def service(answer=answer_for):
    """A fake transport that streams one answer for each request and keeps every request it got."""
    return u8.FakeTransport(lambda n, request: u8.ListStream(
        u8.answer_chunks(thought="thinking about it", text=answer(request["body"]))))


def writers(transport, box=None):
    return u8.make_client(box or u8.box_both(), transport)


def seen(transport):
    """For each writer call: the task's first words, the model, and whether thinking was on."""
    return [{"task": r["body"]["messages"][-1]["content"].splitlines()[0], "model": r["body"]["model"],
             "thinking": r["body"].get("thinking") or r["body"].get("reasoning")} for r in transport.requests]


def main():
    ask = json.loads(sys.argv[1])
    bridge = load("intake_bridge", PRES / "intake" / "interview-app" / "bridge" / "intake_bridge.py")
    notes = Path(ask["notes_dir"])
    notes.mkdir(parents=True, exist_ok=True)

    def reader():
        if ask.get("price") is None:
            raise RuntimeError("no price today")
        return ask["price"]

    transport = service()
    result = helpers.refresh(
        {"worker_url": ask["worker_url"], "token": ask["token"], "company_id": "acme"},
        http=bridge._http, box_token=ask["box_token"], writers=writers(transport), notes_dir=notes,
        profiles=[COMPANY, OFFER], reader=reader, last_path=notes / "last-price.json", today=ask["today"])
    print(json.dumps(dict(result, calls=seen(transport))))


if __name__ == "__main__":
    main()
