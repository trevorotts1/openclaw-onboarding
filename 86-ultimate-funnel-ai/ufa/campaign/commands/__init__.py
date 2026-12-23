"""Shared interaction and recall (F09): one dispatcher behind every door."""
from .dispatcher import SAY_GO, Dispatcher  # noqa: F401
from .doors import command_for, corrected, understood  # noqa: F401
from .own_actions import NO_APP  # noqa: F401
