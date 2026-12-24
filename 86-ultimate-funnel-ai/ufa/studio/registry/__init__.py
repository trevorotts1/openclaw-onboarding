"""F66 — engine: app command registry and origin tag.

    from ufa.studio.registry import Command, install, register, register_all

Studio modules declare their commands (name, input shape, handler, needs no model); the dispatcher calls
`register_all` for the modules it is given, and the pending-commands script runs every registered no-model
command. A command carrying an origin gets that origin on each step and card event; picture and stopped cards
are emitted only when an origin is given.
"""
from .registry import OPEN_INPUTS, Command, declared_commands, install, register, register_all

__all__ = ["OPEN_INPUTS", "Command", "declared_commands", "install", "register", "register_all"]
