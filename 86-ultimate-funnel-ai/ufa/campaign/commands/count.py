"""The count script: the records Convert & Flow hands over, counted by the engine's one Counting.

    python3 -m ufa.campaign.commands.count count --client <id> --run <id> --kind sign_up|payment|booking|attendance --file <json>

`--file` holds the records for this client and campaign: a JSON list of records, or one record as a
JSON object (a list under "records" is read too). Each record is counted once by its own id: a sign-up
and an attendance by `source_record_id`, a payment by `event_id`, a booking by `booking_record_id`. A
record handed in twice is counted once. A record with no id of its own is refused by its field's name
and nothing of it is counted; the other records still are. `commands/run.py` hands the word `count`
to `main(argv)`.

Exit codes: 0 every record counted or already counted; 3 a request or a record was refused; 4 the run
failed. One JSON line is printed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):  # started as a file: the skill folder is not on the path yet
    sys.path[0] = str(Path(__file__).resolve().parents[3])

from ufa.campaign import composition  # noqa: E402
from ufa.campaign.composition.joins import KINDS, OWN_ID, count_record  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402

DONE, REFUSED, FAILED = 0, 3, 4
LINE = 300


class Said(Exception):
    """The request is refused in one plain line."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        if message.startswith("the following arguments are required: "):
            message = "missing option: " + message.rsplit(": ", 1)[-1]
        elif message.startswith("unrecognized arguments: ") or "invalid choice" in message:
            message = "an option or its value is not one this script takes"
        raise Said(message)


def _load(path):
    """The records in the JSON file `path`, as a list. A broken file is refused in one plain line."""
    try:
        text = Path(path).read_text(encoding="utf-8")
        data = json.loads(text, parse_constant=lambda token: _raise(ValueError(token)))
    except OSError:
        raise Said("--file cannot be read") from None
    except (ValueError, UnicodeDecodeError):
        raise Said("--file is not JSON") from None
    if isinstance(data, dict) and set(data) == {"records"} and isinstance(data["records"], list):
        data = data["records"]
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise Said("--file is not a list of records")
    return data


def _raise(error):
    raise error


def _lines(store, client_id, run_id):
    return len(store.find(client_id, "assignment_outcome", run_id=run_id))


def _say(code, payload):
    print(json.dumps(payload, sort_keys=True))
    return code


def main(argv=None):
    """`argv` is the full argument list with the word `count` first. Returns the exit code."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["count"]:
        argv = argv[1:]
    asked = {"kind": None, "client_id": None, "run_id": None}
    try:
        parser = Parser(prog="count", description="Count the records Convert & Flow hands over, once by each record's own id.")
        parser.add_argument("--client", required=True, dest="client_id", metavar="ID")
        parser.add_argument("--run", required=True, dest="run_id", metavar="ID")
        parser.add_argument("--kind", required=True, choices=KINDS)
        parser.add_argument("--file", required=True, dest="file")
        options = parser.parse_args(argv)
        asked = {"kind": options.kind, "client_id": options.client_id, "run_id": options.run_id}
        data = _load(options.file)
        engine = composition.compose()
    except Said as why:
        return _say(REFUSED, {**asked, "state": "refused", "why": str(why)})
    except (Refusal, records.ContractError) as why:
        return _say(REFUSED, {**asked, "state": "refused", "why": " ".join(str(why).split())[:LINE]})
    except Exception as exc:  # noqa: BLE001 - a run that stopped is reported, never hidden
        return _say(FAILED, {**asked, "state": "failed", "why": type(exc).__name__})

    counted, repeated, refused, results = [], [], [], []
    try:
        engine.move.require_writable(options.client_id, options.run_id)
        campaign = engine.store.get(options.client_id, "campaign", options.run_id)
        scope = {"client_id": options.client_id, "run_id": options.run_id,
                 **({name: campaign[name] for name in ("workspace_id", "location_id")} if campaign else {})}
        for index, record in enumerate(data):
            own_id = record.get(OWN_ID[options.kind]) if isinstance(record, dict) else None
            before = _lines(engine.store, options.client_id, options.run_id)
            try:
                outcome = count_record(engine.counting, engine.store, options.kind, record, scope=scope)
            except (Refusal, ValueError) as why:
                refused.append({"index": index, "id": own_id, "why": " ".join(str(why).split())[:LINE]})
                continue
            new = _lines(engine.store, options.client_id, options.run_id) - before
            (counted if new else repeated).append(own_id)
            results.append({"index": index, "id": own_id, "counted": bool(new),
                            "outcome": outcome.get("state") if isinstance(outcome, dict) else None})
    except (Refusal, ValueError) as why:  # the campaign lookup itself was refused
        return _say(REFUSED, {**asked, "state": "refused", "why": " ".join(str(why).split())[:LINE],
                              "counted": counted, "repeated": repeated, "refused": refused, "results": results})
    except Exception as exc:  # noqa: BLE001 - whatever stopped is named by its kind, never by its text
        return _say(FAILED, {**asked, "state": "failed", "why": type(exc).__name__,
                             "counted": counted, "repeated": repeated, "refused": refused, "results": results})
    payload = {**asked, "state": "refused" if refused else "done", "records": len(data), "counted": len(counted),
               "repeated": len(repeated), "refused": refused, "results": results}
    return _say(REFUSED if refused else DONE, payload)


if __name__ == "__main__":
    sys.exit(main())
