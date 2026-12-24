"""F116 - engine moving a company's campaigns between the box and the app.

Every side that builds its dispatcher or scheduler must pass its own guard:

    box:  Dispatcher(store, now, ..., move=Move(store, side="box"))
    app:  Dispatcher(store, now, ..., move=Move(store, side="app"))
    box:  Scheduler(host=..., store=store, ..., move=Move(store, side="box"))
    app:  Scheduler(host=..., store=store, ..., move=Move(store, side="app"))

F95 (the app's dispatcher) must pass move=Move(store, side="app"); the box's composition passes side="box".
"""
from .move import STAMP_KIND, Move, check_move_file, move_digest

__all__ = ["Move", "STAMP_KIND", "check_move_file", "move_digest"]
