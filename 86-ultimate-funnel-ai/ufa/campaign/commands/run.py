"""The run script: the chat door to the one dispatcher, for the agent on this box. No model is called in it.

    python3 -m ufa.campaign.commands.run --client <id> --run <id> --action <name> --inputs-file <json> [--target-file <json>] [--approval <id>]
    python3 -m ufa.campaign.commands.run connect --client <id> --location <id> --domain <host>
    python3 -m ufa.campaign.commands.run prove --client <id>
    python3 -m ufa.campaign.commands.run count --client <id> --run <id> --kind sign_up|payment|booking|attendance --file <json>
    python3 -m ufa.campaign.commands.run move --client <id> [--back] [--campaigns-only]

The first command builds `ufa.campaign.composition.compose()`, makes the Command with `commands/doors.py` command_for
(door 'chat'), gives it to `engine.dispatcher.submit` and prints the Result as one JSON line. An action that needs no
campaign yet (campaign.start) works without --run. The other four words are each carried out by their own file,
imported only when the word is given; run.py holds no logic for them. For a company whose campaigns moved to the
app the Command goes to the cloud door (F115) instead, and the app's answer is printed. Exit 0: done or waiting. 3: refused, or the
request was not one this script can send. 4: failed, or any outcome that is not known to be done.
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

if __package__ in (None, ""):  # started as a file: the skill folder is not on the path yet
    sys.path[0] = str(Path(__file__).resolve().parents[3])

from ufa.campaign.commands import doors  # noqa: E402
from ufa.campaign.commands.dispatcher import target_of  # noqa: E402
from ufa.core.contracts import records, tables, validate  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402
from ufa.doors.cloud import door_for  # noqa: E402

WORDS = {"connect": "connect", "prove": "connect", "count": "count", "move": "move"}
FORM = "python3 -m ufa.campaign.commands.run"
FORMS = (f"{FORM} --client <id> --run <id> --action <name> --inputs-file <json> [--target-file <json>] [--approval <id>]",
         f"{FORM} connect --client <id> --location <id> --domain <host>", f"{FORM} prove --client <id>",
         f"{FORM} count --client <id> --run <id> --kind sign_up|payment|booking|attendance --file <json>",
         f"{FORM} move --client <id> [--back] [--campaigns-only]")
DONE = ("done", "waiting_on_owner", "running")
AGENT = {"kind": "agent", "id": "run-script"}
# A broken field is said in these words, never in the client's own, which a check's message may quote.
SAY = {"missing": "is required", "unknown_field": "is not a field it takes", "not_allowed": "is not one of the values allowed here",
       "bad_form": "is not in the required form", "out_of_range": "is out of range"}


class Said(Exception):
    """A request this script will not send: one plain line, exit 3."""


class Parser(argparse.ArgumentParser):
    """Argparse, with a missing or unknown option said in one plain line that never quotes what was typed."""

    def error(self, message):
        if message.startswith("the following arguments are required: "):
            message = "missing option: " + message.rsplit(": ", 1)[-1]
        elif message.startswith("unrecognized arguments: "):
            message = "an option is not known"
        raise Said(message)


def parse(argv):
    parser = Parser(prog=FORM.removeprefix("python3 -m "), description="Ask the ultimate-funnel engine for one thing, with no model call.",
                    epilog="The five forms:\n  " + "\n  ".join(FORMS), formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--client", required=True, metavar="ID", help="the client (the company id Command Center uses)")
    parser.add_argument("--run", metavar="ID", help="the campaign; not needed by an action that has none yet (campaign.start)")
    parser.add_argument("--action", required=True, metavar="NAME", help="a name from actions.json")
    parser.add_argument("--inputs-file", required=True, metavar="JSON", help="a JSON object: the action's inputs")
    parser.add_argument("--target-file", metavar="JSON", help='a JSON object such as {"kind": "page", "id": "..."}; the campaign unless named')
    parser.add_argument("--approval", action="append", default=[], metavar="ID", help="the id of a yes the owner gave; may be given twice")
    return parser.parse_args(argv)


def read(kind, path):
    """The JSON object in the file `path`. A broken file is said in one plain line that never quotes it."""
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=lambda token: _raise(ValueError(token)))
    except OSError:
        raise Said(f"{kind} cannot be read") from None
    except (ValueError, UnicodeDecodeError):
        raise Said(f"{kind} is not JSON") from None
    if not isinstance(value, dict):
        raise Said(f"{kind} is not a JSON object")
    return value


def _raise(error):
    raise error


def plain(problem):
    """One field's trouble in plain words, with no value or client-typed field name quoted."""
    if problem.code == "unknown_field":
        return f"the request {SAY[problem.code]}"
    if problem.message.startswith("a secret never goes into a record"):
        return problem.message
    where = problem.where or "the request"
    return " ".join(f"{where} {SAY.get(problem.code, problem.message)}".split())


def default_target(action, run_id, inputs):
    """The thing the action changes, worked out the way the dispatcher works it out for its own actions."""
    if action not in tables.actions():
        return {"kind": "campaign", "id": run_id}
    try:
        return target_of(action, run_id, inputs)
    except KeyError as why:
        raise records.ContractError("command", [validate.Problem(f"inputs.{why.args[0]}", "missing", "is required")]) from None


def make(engine, options):
    """(what sends the one Command, the Command, a Result already known when nothing may be sent)."""
    store, client = engine.store, options.client
    inputs = read("--inputs-file", options.inputs_file)
    named = read("--target-file", options.target_file) if options.target_file else None
    if named is not None:
        broken = validate.problems(named, {"$ref": "common.json#/$defs/object_ref"}, "common.json", "target")
        if broken:
            raise records.ContractError("command", broken)
    run_id = options.run
    door = door_for(engine) if getattr(engine, "move", None) else None
    if door and door.app_on(client, run_id=run_id or "run-new"):  # the app's campaign: this box's copy may be old or missing
        return for_the_app(door, store, options, inputs, named)
    campaign = store.get(client, "campaign", run_id) if run_id else None
    if run_id is None:
        campaigns = store.find(client, "campaign")
        if len(campaigns) > 1:
            raise Said(f"this client has {len(campaigns)} campaigns; give one with --run")
        campaign, run_id = (campaigns[0], campaigns[0]["run_id"]) if campaigns else (None, "run-new")
    if campaign is None and options.action != "campaign.start":
        raise Said("There is no such campaign.")
    bindings = store.find(client, "binding")
    binding = bindings[0] if len(bindings) == 1 else None
    request_key = f"request:{uuid.uuid4().hex}"
    if campaign is not None:
        command = doors.command_for(
            store, client, run_id, binding_id=binding["binding_id"] if binding else "not-found", principal=dict(AGENT),
            source_channel="chat", request_key=request_key, action=options.action, inputs=inputs,
            target=named or default_target(options.action, run_id, inputs), approval_refs=options.approval, origin={"door": "chat"})
        if binding is None:
            return engine.dispatcher, command, engine.dispatcher.refuse(
                command, "missing_prerequisite", "This client's one account is not connected clearly, so nothing was done.",
                "Connect this client's account first.")
        return engine.dispatcher, command, None
    command = records.new(
        "command", client_id=client, workspace_id=binding["workspace_id"] if binding else client,
        location_id=binding["location_id"] if binding else "not-connected", run_id=run_id, command_id=f"command:{uuid.uuid4().hex}",
        request_key=request_key, source_channel="chat", principal=dict(AGENT), binding_id=binding["binding_id"] if binding else "not-found",
        action=options.action, target=named or {"kind": "campaign", "id": run_id}, expected_revision=0, inputs=inputs,
        approval_refs=options.approval, origin={"door": "chat"})
    return engine.dispatcher, command, None


def for_the_app(door, store, options, inputs, named):
    """The same three for a company whose campaigns are in the app: nothing here is read from this box's copy but its only id."""
    runs = [found["run_id"] for found in store.find(options.client, "campaign")]
    run_id = options.run or (runs[0] if len(runs) == 1 else None)
    if run_id is None and options.action != "campaign.start":
        raise Said("give the campaign with --run")
    target = named or default_target(options.action, run_id or "run-new", inputs)
    command = records.new(
        "command", client_id=options.client, workspace_id=options.client, location_id="not-connected", run_id=run_id or "run-new",
        command_id=f"command:{uuid.uuid4().hex}", request_key=f"request:{uuid.uuid4().hex}", source_channel="chat",
        principal=dict(AGENT), binding_id="not-found", action=options.action, target=target, expected_revision=0, inputs=inputs,
        approval_refs=options.approval, origin={"door": "chat"})
    # The app opens the chat on the campaign this names.
    page_ref = None if options.action == "campaign.start" else target["id"] if target["kind"] == "page" else run_id
    return SimpleNamespace(submit=lambda asked: door.submit(asked, page_ref=page_ref)), command, None


def main(argv=None, compose=None):
    """Run one word of the script and return its exit code. `compose` is handed in by tests only."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] and argv[0] in WORDS:
        return __import__(f"{__package__}.{WORDS[argv[0]]}", fromlist=["main"]).main(argv)
    try:
        options = parse(argv)
        if compose is None:
            from ufa.campaign.composition import compose
        dispatcher, command, known = make(compose(), options)
        result = known if known is not None else dispatcher.submit(command)
    except Said as why:
        print(f"Refused: {why}", file=sys.stderr)
        return 3
    except Refusal as why:
        print(f"Refused: {' '.join(str(why).split())}", file=sys.stderr)
        return 3
    except records.ContractError as why:
        print(f"Refused: {plain(why.problems[0]) if why.problems else 'the request broke its contract'}", file=sys.stderr)
        return 3
    except Exception as why:  # noqa: BLE001  nothing came back to say whether the engine got as far as acting
        print(f"Failed: {type(why).__name__}; whether anything was done is not known", file=sys.stderr)
        return 4
    print(records.canonical(result))
    if "state" not in result:  # the app's own answer
        return 0 if result.get("ok") is True else 3
    return 0 if result["state"] in DONE else 3 if result["state"] == "refused" else 4


if __name__ == "__main__":
    sys.exit(main())
