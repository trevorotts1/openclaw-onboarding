# fast-guards.d

Guard scripts (`.sh`) live here, one file per guard.

New guards: also add the guard's registration as its own
`fast-guards.d/<guard-name>.json` file — one guard entry per file, same
schema as an entry in `../fast-guards.json` (`name`, `was`, `script`,
`python311`, `events`). Do not append new entries to `fast-guards.json`;
the existing entries there stay put. `fast_guards.py` `load()` reads both
sources and fails hard on duplicate guard names.
