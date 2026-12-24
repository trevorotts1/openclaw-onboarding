"""Move this company's campaigns from this box into the app, or back, from start to finish (Design 7, F116).

    python3 -m ufa.campaign.commands.move move --client <id> [--back] [--campaigns-only]

`commands/run.py` hands the word `move` to `main(argv)`. The steps, in this order:

    1. ask Command Center whether this company is paired with the app; until it says yes nothing is locked
    2. lock this box's campaigns and make the one move file (`Move.export_move`)
    3. give the file to Command Center, which signs it and hands it to the app
    4. stamp the campaigns moved (`Move.finish_move`); from then on this box never writes one

Everything stays readable on this box; nothing is deleted. The same command again finishes a move that was
cut, and changes nothing when the move is done. A plain no from the app releases the lock; an answer that
did not arrive keeps it, because the app may already hold the campaigns.

`--back` is the same move the other way: take the app's move file (the app goes on writing), store it here,
and only when the app says it gave the campaigns up keep what was stored and write them again.

One JSON line is printed. Exit codes: 0 done, 3 refused, 4 failed.
"""
from __future__ import annotations

import sys
from urllib.parse import quote

from ufa.campaign.move.move import COMPANY_MARK, check_move_file, move_digest
from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NotAvailable, Refusal

from .connect import EXIT_DONE, EXIT_FAILED, EXIT_REFUSED, _compose, _line, _out, _Parser

ROUTE = "/api/funnel-studio/move"
AGAIN = "Run the same command again; it is safe to repeat."
NO_ANSWER = "Command Center gave no clear answer"
ON_THE_BOX = "This command moves campaigns between the client's box and the app. Run it on the client's box."


def _parser():
    parser = _Parser(prog="ufa-move", description="Move this company's campaigns from this box into the app, or back.")
    parser.add_argument("word", choices=("move",))
    parser.add_argument("--client", required=True)
    parser.add_argument("--back", action="store_true", help="move them from the app back to this box")
    parser.add_argument("--campaigns-only", action="store_true",
                        help="go on although pages and quizzes stay on the side that made them")
    return parser


def main(argv=None, compose=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        asked = _parser().parse_args(argv)
        return (_back if asked.back else _move)((compose or _compose)(), asked.client, asked.campaigns_only)
    except SystemExit as why:  # --help
        return int(why.code or 0)
    except NotAvailable as why:
        return _out({"word": "move", "state": "failed", "failure_code": why.code, "message": _line(why)}, EXIT_FAILED)
    except (Refusal, records.ContractError) as why:
        return _out({"word": "move", "state": "refused", "failure_code": getattr(why, "code", "invalid_input"),
                     "message": _line(why)}, EXIT_REFUSED)
    except Exception as why:  # noqa: BLE001 - one JSON line, never a traceback
        return _out({"word": "move", "state": "failed", "failure_code": "failed",
                     "message": _line(f"It failed: {type(why).__name__}. {AGAIN}")}, EXIT_FAILED)


def _ask(host, method, path, body=None):
    """(Command Center's answer, a plain no in its own words or None). No clear answer is NotAvailable."""
    try:
        status, answer = host.cc_request(method, path, body)
    except NotAvailable:
        raise
    except Exception:  # noqa: BLE001 - a call that broke off says nothing about what was done
        raise NotAvailable(NO_ANSWER) from None
    if status == 200 and isinstance(answer, dict) and answer.get("ok") is True:
        return answer, None
    said = isinstance(answer, dict) and answer.get("refusal") and answer.get("message")
    if isinstance(status, int) and 400 <= status < 500 and isinstance(answer, dict) and answer.get("refusal"):
        return None, str(said or "Command Center refused the move.")
    raise NotAvailable(str(said or NO_ANSWER))


def _done(client_id, run_ids, digest, message):
    return _out({"word": "move", "state": "done", "client_id": client_id, "run_ids": run_ids, "digest": digest,
                 "message": message}, EXIT_DONE)


def _move(engine, client_id, campaigns_only):
    move, store = engine.move, engine.store
    if move.side != "box":
        raise Refusal(ON_THE_BOX)
    mark = move.stamp(client_id, COMPANY_MARK)
    stamps = {found["run_id"]: move.stamp(client_id, found["run_id"]) for found in move.campaigns(client_id)}
    if (mark and mark["state"] == "moved" and mark["to"] == "app"
            and all(found and found["state"] == "moved" and found["to"] == "app" for found in stamps.values())):
        return _done(client_id, sorted(stamps), mark["digest"], "The campaigns were already moved to the app; nothing was changed.")

    under_way = any(found and found["state"] == "moving" for found in (mark, *stamps.values()))
    if not under_way and not campaigns_only:
        left = {kind: len(store.find(client_id, kind)) for kind in ("page_revision", "quiz")}
        if any(left.values()):
            raise Refusal(f"This box also holds {left['page_revision']} page(s) and {left['quiz']} quiz(zes). The move carries "
                          "campaign records only; those stay here, readable, and are not in the app. Nothing was changed. "
                          "To go on, add --campaigns-only.")

    try:
        _, no = _ask(engine.host, "GET", f"{ROUTE}?client={quote(client_id, safe='')}")
    except NotAvailable as why:
        raise NotAvailable(f"{str(why).rstrip('.')}. Nothing was changed. {AGAIN}") from None
    if no:
        raise Refusal(f"{no} Nothing was changed.")

    with store.transaction(client_id):
        move_file = move.export_move(client_id, "app")
        move.mark_company("moving", move_file)
    try:
        answer, no = _ask(engine.host, "POST", ROUTE, {"move_file": move_file})
        if answer is not None and answer.get("digest") != move_file["digest"]:
            raise NotAvailable("The app's answer is for another move")
    except NotAvailable as why:
        raise NotAvailable(f"{str(why).rstrip('.')}, so it is not known whether the app has the campaigns. "
                           f"They stay locked here. {AGAIN}") from None
    if no and under_way:  # the first try may have reached the app, so this no does not release the lock
        raise Refusal(f"{no} An earlier try may have reached the app, so the campaigns stay locked here.")
    with store.transaction(client_id):
        if no:
            if move_file["campaigns"]:
                move.cancel_move(client_id, "app", lambda *_: False)
            move.mark_company("moved", move_file, to="box")
        else:
            move.finish_move(move_file)
            move.mark_company("moved", move_file)
    if no:
        raise Refusal(f"{no} This box writes its campaigns as before.")
    return _done(client_id, [found["run_id"] for found in move_file["campaigns"]], move_file["digest"],
                 f"Moved {len(move_file['campaigns'])} campaign(s) to the app. This box keeps them to read and no longer writes them. "
                 "The company can now be switched on in /admin.")


def _back(engine, client_id, campaigns_only):
    move, store = engine.move, engine.store
    if move.side != "box":
        raise Refusal(ON_THE_BOX)
    mark, own = move.stamp(client_id, COMPANY_MARK), {found["run_id"]: found for found in move.campaigns(client_id)}
    if not mark or mark["to"] == "box":
        return _done(client_id, sorted(own), mark and mark["digest"], "The campaigns are on this box already; nothing was changed.")
    if mark["state"] != "moved":
        raise Refusal("A move into the app was cut off. Finish that one first: run this command without --back.")

    try:
        answer, no = _ask(engine.host, "GET", f"{ROUTE}?client={quote(client_id, safe='')}&back=1")
    except NotAvailable as why:
        raise NotAvailable(f"{str(why).rstrip('.')}. Nothing was changed. {AGAIN}") from None
    if no:
        raise Refusal(f"{no} Nothing was changed.")
    move_file, stays = check_move_file(answer.get("move_file")), answer.get("stays") or {}
    lost = sorted(set(own) - {found["run_id"] for found in move_file["campaigns"]})
    if lost:
        raise Refusal(f"The app's answer does not hold campaign {lost[0]}, so nothing was moved.")
    if any(stays.values()) and not campaigns_only:
        raise Refusal(f"The app also holds {stays.get('pages')} page(s) and {stays.get('quizzes')} quiz(zes). The move carries "
                      "campaign records only; those stay in the app, and this box will not have them. Nothing was changed. "
                      "To go on, add --campaigns-only.")

    # The app names the company by its own id; here every record goes back under this box's ids.
    bindings = store.find(client_id, "binding")
    workspace = bindings[0]["workspace_id"] if len(bindings) == 1 else client_id
    here = {**move_file, "company_id": client_id, "campaigns": [
        {**found, "client_id": client_id, "workspace_id": own.get(found["run_id"], {}).get("workspace_id", workspace)}
        for found in move_file["campaigns"]]}
    here["digest"] = move_digest(here)
    with store.transaction(client_id):  # kept only when the app gave them up; any raise below undoes it
        move.import_move(here)
        try:
            answer, no = _ask(engine.host, "POST", ROUTE, {"move_file": move_file})
            if answer is not None and answer.get("digest") != move_file["digest"]:
                raise NotAvailable("The app's answer is for another move")
        except NotAvailable as why:
            raise NotAvailable(f"{str(why).rstrip('.')}, so it is not known whether the app gave the campaigns up. "
                               f"This box does not write them yet. {AGAIN}") from None
        if no:
            raise Refusal(f"{no} Nothing was changed on this box.")
    return _done(client_id, sorted(found["run_id"] for found in here["campaigns"]), here["digest"],
                 f"Moved {len(here['campaigns'])} campaign(s) back to this box, which writes them again. "
                 "The app keeps them to read and is switched off for this company.")


if __name__ == "__main__":
    sys.exit(main())
