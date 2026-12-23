"""F60: the one place where the engine is put together.

    from ufa.campaign.composition import compose
    engine = compose()                    # the OpenClaw box; compose(host) for any other machine
    engine.dispatcher.submit(command)     # chat, claude-nine and a queued Command Center command
    engine.scheduler.tick(client_id)      # the checks on a clock

Putting it together starts nothing: no job, no schedule, no message and no provider call. The pending
commands script (F09) asks for `dispatcher_for(client_id)` and the tick script (F50) for `scheduler()`.
"""
from .engine import Engine, compose, dispatcher_for, scheduler

__all__ = ["Engine", "compose", "dispatcher_for", "scheduler"]
