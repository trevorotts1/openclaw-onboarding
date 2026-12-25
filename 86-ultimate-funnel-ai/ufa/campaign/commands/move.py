"""Move this company's campaigns from this box into the app, once, from start to finish (Design 7, F116).

    python3 -m ufa.campaign.commands.move move --client <id> [--campaigns-only | --look]

`commands/run.py` hands the word `move` to `main(argv)`. The steps, in this order:

    1. ask Command Center whether this company is paired with the app; until it says yes nothing is locked
    2. lock this box's campaigns and make the one move file (`Move.export_move`)
    3. give the file to Command Center, which signs it and hands it to the app
    4. stamp the campaigns moved (`Move.finish_move`); from then on this box never writes one

Everything stays readable on this box; nothing is deleted. The same command again finishes a move that was
cut, and changes nothing when the move is done. A plain no from the app releases the lock; an answer that
did not arrive keeps it, because the app may already hold the campaigns.

Command Center starts this command for the owner (Settings, Connect Funnel Studio), so no client types it: first
with `--look`, which only says what this box holds and changes nothing, then without it after the owner's yes.

One JSON line is printed. Exit codes: 0 done, 3 refused, 4 failed.
"""
from __future__ import annotations

import sys
from urllib.parse import quote

from ufa.campaign.move.move import COMPANY_MARK
from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NotAvailable, Refusal

from .connect import EXIT_DONE, EXIT_FAILED, EXIT_REFUSED, _compose, _line, _out, _Parser

ROUTE = "/api/funnel-studio/move"
AGAIN = "Try the same again; it is safe to repeat."
NO_ANSWER = "Command Center gave no clear answer"


def _parser():
    parser = _Parser(prog="ufa-move", description="Move this company's campaigns from this box into the app.")
    parser.add_argument("word", choices=("move",))
    parser.add_argument("--client", required=True)
    parser.add_argument("--campaigns-only", action="store_true",
                        help="go on although pages and quizzes made on this box stay on it")
    parser.add_argument("--look", action="store_true", help="only say what this box holds; nothing is changed")
    return parser


def main(argv=None, compose=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        asked = _parser().parse_args(argv)
        engine = (compose or _compose)()
        return _look(engine, asked.client) if asked.look else _move(engine, asked.client, asked.campaigns_only)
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


def _stamps(move, client_id):
    """(the company's stamp, each campaign's stamp, True when everything is already in the app)."""
    if move.side != "box":
        raise Refusal("This command moves campaigns from the client's box into the app. Run it on the client's box.")
    mark = move.stamp(client_id, COMPANY_MARK)
    stamps = {found["run_id"]: move.stamp(client_id, found["run_id"]) for found in move.campaigns(client_id)}
    return mark, stamps, all(found and found["state"] == "moved" and found["to"] == "app" for found in (mark, *stamps.values()))


def _left(store, client_id):
    return {kind: len(store.find(client_id, kind)) for kind in ("page_revision", "quiz")}


def _look(engine, client_id):
    _, stamps, moved = _stamps(engine.move, client_id)
    left = _left(engine.store, client_id)
    return _out({"word": "move", "state": "done", "client_id": client_id, "campaigns": len(stamps),
                 "pages": left["page_revision"], "quizzes": left["quiz"], "moved": moved}, EXIT_DONE)


def _move(engine, client_id, campaigns_only):
    move, store = engine.move, engine.store
    mark, stamps, moved = _stamps(move, client_id)
    if moved:
        return _done(client_id, sorted(stamps), mark["digest"], "The campaigns were already moved to the app; nothing was changed.")

    under_way = any(found and found["state"] == "moving" for found in (mark, *stamps.values()))
    if not under_way and not campaigns_only:
        left = _left(store, client_id)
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


if __name__ == "__main__":
    sys.exit(main())
