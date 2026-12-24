"""The pending-commands script. No model is called anywhere in it.

    python3 -m ufa.campaign.commands.pending --client CLIENT_ID [--run RUN_ID]

For each campaign of the client: the commands Command Center holds, then the due steps that need no
model, then the steps nobody started; at the end whatever is still queued for the view is sent.
Command Center starts it when a command is queued and again on every tick (F52).
"""
from __future__ import annotations

import argparse
import sys

from ufa.core.contracts import records

NOT_MINE = "This is work for the agent, so it is not done from the queue. Ask for it in chat."


def run_pending(dispatcher, client_id, run_id=None):
    """The Results of this turn. Running it again does nothing twice."""
    store, results = dispatcher.store, []
    for campaign in store.find(client_id, "campaign", run_id=run_id):
        for command in dispatcher._queued(client_id, campaign["run_id"]):
            if not dispatcher.reported(command):
                results.append(_run(dispatcher, command))
                dispatcher.report(command, results[-1])
        results += dispatcher.run_due(client_id, campaign["run_id"], doer="no_model", runner="pending-commands",
                                      allowed=dispatcher.no_model_commands())
        dispatcher.report_stuck(client_id, campaign["run_id"])
    store.deliver(client_id)
    return results


def _run(dispatcher, command):
    if command["action"] not in dispatcher.no_model_commands():
        return dispatcher.refuse(command, "unsupported", NOT_MINE)
    try:
        return dispatcher.submit(command)
    except records.ContractError as why:
        return dispatcher.refuse(command, "invalid_input", why)


def main(argv=None, compose=None):
    """`compose(client_id)` returns the wired Dispatcher; F92's composition, over F60's, is that function."""
    parser = argparse.ArgumentParser(prog="pending-commands", description="Run a client's queued commands with no model.")
    parser.add_argument("--client", required=True)
    parser.add_argument("--run")
    asked = parser.parse_args(argv)
    if compose is None:
        try:
            import ufa.campaign.composition  # noqa: F401  without phase one's engine nothing is wired here
            from ufa.studio.composition import dispatcher_for as compose
        except ModuleNotFoundError as why:
            if why.name != "ufa.campaign.composition":
                raise
            print("The campaign engine is not wired on this machine yet, so nothing was run.", file=sys.stderr)
            return 3
    for result in run_pending(compose(asked.client), asked.client, asked.run):
        print(f"{result['command_id']} {result['action']} {result['state']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
