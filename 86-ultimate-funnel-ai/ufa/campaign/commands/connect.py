"""Connect the client's one account, and prove what its box can do (F02).

    python3 -m ufa.campaign.commands.connect connect --client <id> --location <id> --domain <host>
    python3 -m ufa.campaign.commands.connect prove --client <id>

`commands/run.py` hands these two words to `main(argv)` with the full argument list (the word first).
Each call prints ONE JSON line and returns its exit code: 0 done, 3 refused, 4 failed.
When connect falls back to UTC and USD it prints one more plain line saying so.
No credential value is read out, printed or asked for.
"""
from __future__ import annotations

import argparse
import sys

from ufa.adapters.skill44.caf import Caf
from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import NotAvailable, Refusal

EXIT_DONE, EXIT_REFUSED, EXIT_FAILED = 0, 3, 4
CONNECT_COMMAND = "python3 -m ufa.campaign.commands.run connect --client <id> --location <id> --domain <host>"
CAF_READ_SETTINGS = ("GOHIGHLEVEL_API_KEY",)
DEFAULT_TIMEZONE, DEFAULT_CURRENCY, DEFAULT_IDENTITY = "UTC", "USD", "openclaw"
TIMEZONE_CURRENCY_NOTE = ("Time zone and currency were not read from the account; UTC and USD were used. "
                          "Pass --timezone and --currency to set them.")
COMMON = "common.json"
AD_FIELDS = ("ad_workspace_id", "ad_account_id", "channel", "page_id", "dataset_id")


class _Parser(argparse.ArgumentParser):
    """A usage mistake is a refusal with a JSON line, not argparse's exit 2 and usage text."""

    def error(self, message):
        raise Refusal(message)


def _line(text, limit=300):
    return " ".join(str(text).split())[:limit]


def _out(payload, code):
    print(records.canonical(payload))
    return code


def _parser():
    parser = _Parser(prog="ufa-connect", description="Connect this client's one account and prove what its box can do.")
    words = parser.add_subparsers(dest="word", required=True)
    join = words.add_parser("connect", help="store the client's one Binding")
    join.add_argument("--client", required=True)
    join.add_argument("--location", required=True)
    join.add_argument("--domain", required=True)
    join.add_argument("--location-name", default=None)
    join.add_argument("--timezone", default=None)
    join.add_argument("--currency", default=None)
    join.add_argument("--workspace-id", default=None)
    join.add_argument("--brand-id", default=None)
    join.add_argument("--binding-id", default=None)
    join.add_argument("--identity-ref", default=None)
    for name in AD_FIELDS:  # the client's own ad accounts: an ad draft needs the first two
        join.add_argument("--" + name.replace("_", "-"), default=None)
    prove = words.add_parser("prove", help="run the real capability probe and keep what it proves")
    prove.add_argument("--client", required=True)
    return parser


def _compose():
    from ufa.campaign.composition import compose
    return compose()


def main(argv=None, compose=None):
    """One of the two words, as the full argument list with the word first. Returns the exit code."""
    argv = list(sys.argv[1:] if argv is None else argv)
    word = argv[0] if argv else None
    try:
        asked = _parser().parse_args(argv)
    except Refusal as why:
        return _out({"word": word, "state": "refused", "failure_code": why.code, "message": _line(why)}, EXIT_REFUSED)
    except SystemExit as why:  # --help
        return int(why.code or 0)
    try:
        engine = (compose or _compose)()
        return _connect(engine, asked) if asked.word == "connect" else _prove(engine, asked)
    except NotAvailable as why:
        return _out({"word": asked.word, "state": "failed", "failure_code": why.code, "message": _line(why)}, EXIT_FAILED)
    except (Refusal, records.ContractError) as why:
        return _out({"word": asked.word, "state": "refused", "failure_code": getattr(why, "code", "invalid_input"),
                     "message": _line(why)}, EXIT_REFUSED)
    except Exception as why:  # noqa: BLE001 - one JSON line, never a traceback
        return _out({"word": asked.word, "state": "failed", "failure_code": "failed",
                     "message": _line(f"It failed: {type(why).__name__}: {why}")}, EXIT_FAILED)


def _done_binding(binding, *, changed):
    message = "The account is connected." if changed else "The account was already connected; nothing was changed."
    return _out({"word": "connect", "state": "done", "client_id": binding["client_id"], "binding_id": binding["binding_id"],
                 "workspace_id": binding["workspace_id"], "location_id": binding["location_id"], "domain": binding["domain"],
                 "revision": binding["revision"], "changed": changed, "message": message}, EXIT_DONE)


def _account_location(host, location_id):
    """The location's own name, time zone and currency from Skill 44's `caf locations get`; {} when it cannot answer."""
    try:
        outcome = Caf(host, timeout_seconds=30).run_caf(["--location-id", location_id, "locations", "get"],
                                                       settings=CAF_READ_SETTINGS)
    except Exception:  # noqa: BLE001 - an account read that cannot run leaves the caller's own values
        return {}
    if not outcome.ok or not isinstance(outcome.data, dict):
        return {}
    data = outcome.data["location"] if isinstance(outcome.data.get("location"), dict) else outcome.data
    if any(data.get(key) not in (None, location_id) for key in ("id", "locationId")):
        return {}  # another location's details are never used
    found = {}
    name = " ".join(data["name"].split()) if isinstance(data.get("name"), str) else ""
    if name and not validate.problems(name, {"$ref": "#/$defs/line"}, COMMON):
        found["location_name"] = name
    for field, ref in (("timezone", "timezone"), ("currency", "currency")):
        value = data.get(field).strip() if isinstance(data.get(field), str) else ""
        if value and not validate.problems(value, {"$ref": f"#/$defs/{ref}"}, COMMON):
            found[field] = value
    return found


def _connect(engine, asked):
    """Store the client's one Binding: the same account again changes nothing; a second one is refused."""
    client_id, location_id, domain = asked.client, asked.location, asked.domain.strip().lower()
    bindings = engine.store.find(client_id, "binding")
    existing = next((found for found in bindings if found["location_id"] == location_id), None)
    if bindings and existing is None:
        held = bindings[0]
        raise Refusal(f"This client is already connected to its one account (location {held['location_id']}, "
                      f"binding {held['binding_id']}). One client, one account, so location {location_id} was not connected.")
    now_text = records.time_text(engine.now())
    if existing is not None:
        if asked.binding_id and asked.binding_id != existing["binding_id"]:
            raise Refusal(f"This client is already connected to its one account as binding {existing['binding_id']}. "
                          f"One client, one account, so binding {asked.binding_id} was not connected.")
        if asked.workspace_id and asked.workspace_id != existing["workspace_id"]:
            raise Refusal(f"This client's one account is connected in workspace {existing['workspace_id']}. "
                          f"One client, one account, so workspace {asked.workspace_id} was not connected.")
        changed = {name: value for name, value in (
            ("domain", domain), ("location_name", asked.location_name), ("timezone", asked.timezone),
            ("currency", asked.currency), ("brand_id", asked.brand_id), ("identity_ref", asked.identity_ref),
            *((name, getattr(asked, name)) for name in AD_FIELDS))
            if value is not None and value != existing[name]}
        if not changed:
            return _done_binding(existing, changed=False)
        record = records.check("binding", {**existing, **changed, "revision": existing["revision"] + 1,
                                           "last_confirmed_at": now_text})
        return _done_binding(engine.access.add_binding(record), changed=True)
    account = {} if (asked.location_name and asked.timezone and asked.currency) else _account_location(engine.host, location_id)
    timezone, currency = asked.timezone or account.get("timezone"), asked.currency or account.get("currency")
    record = records.check("binding", {
        "schema_version": records.SCHEMA_VERSION, "client_id": client_id,
        "workspace_id": asked.workspace_id or client_id, "location_id": location_id,
        "binding_id": asked.binding_id or f"binding-{location_id}", "revision": 1,
        "location_name": asked.location_name or account.get("location_name") or location_id,
        "brand_id": asked.brand_id or client_id, **{name: getattr(asked, name) for name in AD_FIELDS},
        "domain": domain, "permitted_operations": sorted(tables.actions()),
        "identity_ref": asked.identity_ref or DEFAULT_IDENTITY, "last_confirmed_at": now_text,
        "timezone": timezone or DEFAULT_TIMEZONE, "currency": currency or DEFAULT_CURRENCY})
    code = _done_binding(engine.access.add_binding(record), changed=True)
    if timezone is None and currency is None:
        print(TIMEZONE_CURRENCY_NOTE)
    return code


def _proof_at(info):
    given = info.get("last_proof_at")
    if isinstance(given, str) and not validate.problems(given, {"$ref": "#/$defs/time"}, COMMON):
        return given
    return None


def _prove(engine, asked):
    """Run Access's own probe reader: a route is never a proof, so only a recorded owner proof is kept."""
    client_id = asked.client
    bindings = engine.store.find(client_id, "binding")
    if not bindings:
        raise Refusal("This client's account is not connected yet. Run: " + CONNECT_COMMAND)
    if len(bindings) != 1:
        raise Refusal(f"This client has {len(bindings)} connected accounts ({', '.join(b['binding_id'] for b in bindings)}); "
                      f"prove needs one client with one account.")
    binding_id = bindings[0]["binding_id"]
    now_text = records.time_text(engine.now())
    answers = engine.access.probe_answers(client_id, binding_id)
    proved, route_found, blocked, unknown = [], [], [], 0
    for operation in sorted(tables.actions()):
        info = answers.get(operation) if isinstance(answers, dict) else None
        info = info if isinstance(info, dict) else {}
        if info.get("allowed") is True:
            proof_at = _proof_at(info)
            if proof_at is None:
                route_found.append(operation)
            else:
                engine.access.remember_proof(client_id, binding_id, operation, proof_at)
                proved.append(operation)
        elif info.get("allowed") is False:
            blocked.append(operation)
        else:
            unknown += 1
    if proved:
        message = (f"The probe proved {len(proved)} of {len(tables.actions())} operations from a recorded owner proof; "
                   f"a browser route exists for {len(route_found)} operations with no proof yet. "
                   f"{len(blocked)} are blocked and {unknown} stay unknown.")
    else:
        message = (f"A browser route exists for {len(route_found)} operations; none are proven until the owner's proof run. "
                   f"{len(blocked)} are blocked and {unknown} stay unknown.")
    return _out({"word": "prove", "state": "done", "client_id": client_id, "binding_id": binding_id,
                 "route_found": route_found, "proved": proved, "blocked": blocked, "unknown": unknown,
                 "checked_at": now_text, "message": message}, EXIT_DONE)


if __name__ == "__main__":
    sys.exit(main())
