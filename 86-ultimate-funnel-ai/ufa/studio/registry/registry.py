"""F66 — the studio command registry: modules under ufa/studio/ declare commands and the dispatcher picks them up.

A studio module declares its commands in one of three ways:

    class Module:
        module, ACTIONS, INPUTS, handle
        def register(self, dispatcher): ...      # register each action with its input schema

    COMMANDS = [Command(name, input_schema, handler, no_model=True), ...]   # module-level
    COMMANDS = {"name": (input_schema, handler, no_model), ...}             # or a mapping

    class Module:
        module, ACTIONS, handle                   # no input schemas declared: an open object, checked by handle

Passing the module instance to Dispatcher(..., modules=[...]) registers its commands. A module whose only job
is to answer an action of actions.json (`handle`, no `ACTIONS`) is left to the dispatcher's own table.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, NamedTuple, Optional, Tuple


class Command(NamedTuple):
    """One command a studio module declares."""

    name: str
    inputs: Dict[str, Any]
    handler: Callable[[Dict[str, Any]], Dict[str, Any]]
    no_model: bool = True


OPEN_INPUTS = {"type": "object"}


def _command(item, name=None) -> Command:
    if isinstance(item, Command):
        return item._replace(name=name) if name is not None else item
    if isinstance(item, dict):
        return Command(name if name is not None else item["name"], item.get("inputs", OPEN_INPUTS),
                       item["handler"], item.get("no_model", True))
    return Command(name, *item) if name is not None else Command(*item)


def declared_commands(module) -> Tuple[Command, ...]:
    """Every command a studio module declares without a register method."""
    listed = getattr(module, "COMMANDS", None)
    if listed is not None:
        if isinstance(listed, dict):
            return tuple(_command(value, name) for name, value in listed.items())
        return tuple(_command(item) for item in listed)
    actions = getattr(module, "ACTIONS", None)
    handle = getattr(module, "handle", None)
    if actions and callable(handle):
        schemas = getattr(module, "INPUTS", None) or {}
        return tuple(Command(action, schemas.get(action, OPEN_INPUTS), handle, getattr(module, "no_model", True))
                     for action in actions)
    return ()


def register(dispatcher, module) -> None:
    """Declare one studio module's commands to the dispatcher."""
    hook = getattr(module, "register", None)
    if callable(hook):
        hook(dispatcher)
        return
    answered = getattr(dispatcher, "_handlers", {})
    for command in declared_commands(module):
        if answered.get(command.name) == command.handler:
            continue  # the action table already gave this module (F39, F40, F42) its own action
        dispatcher.register(command.name, command.inputs, command.handler, no_model=command.no_model)


def register_all(dispatcher, modules: Iterable[Any]) -> None:
    """Pick up every module that declares commands; modules that do not are skipped."""
    for module in modules:
        if (callable(getattr(module, "register", None)) or getattr(module, "COMMANDS", None) is not None
                or (getattr(module, "ACTIONS", None) and callable(getattr(module, "handle", None)))):
            register(dispatcher, module)


install = register_all
