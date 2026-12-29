"""DEFECT 5 -- dispatcher._prompt_routing_stamp compared provider SPELLING,
not provider IDENTITY, and silently fell back to the default wave width.

THE DEFECT (measured on the shipped table, this box, 2026-09-05)

    model_router.resolve_alias("deepseek-v4.1-flash")["provider"]  -> 'deepseek'
    capacity.probe()["provider"]                               -> 'deepseek-direct'

`route["provider"]` comes from model_catalog.json, which spells the provider
"deepseek"; resolve_alias() normalises the served_ids KEYS but passes the
catalog's own provider string straight through. `probe_res["provider"]` is
always canonical, because capacity.detect() runs every id through
capacity.normalize_provider(). The stamp compared the two raw strings:

    elif isinstance(available, int) and available > 0 \\
            and probe_provider == routed_provider:

'deepseek' != 'deepseek-direct', so that branch was FALSE on every DeepSeek
route -- the department default for authoring, prompt_authoring and the
reasoning classes. A real measured ceiling (2,500 for Flash, 500 for Pro) was
discarded and the P4-PROMPT fan-out silently ran at DEFAULT_MAX_WORKERS.

WHY IT WAS NEVER CAUGHT: tests/test_fix11_mode_axis.py builds its probe fixture
from `_DS_PROVIDER = model_router.resolve_alias(...)["provider"]` -- the ROUTER's
spelling. Feeding the router's own string back in makes the raw equality true, so
those tests never exercise the mismatch that a real capacity.probe() produces.
These tests use capacity.PROVIDER_DEEPSEEK_DIRECT -- the value the real probe
actually returns -- so the two sides differ exactly as they do in production.

THE FIX: fold BOTH sides through capacity.normalize_provider (the one cap-table
authority) before comparing, and make an UNRESOLVABLE identity loud on stderr
and in the phase sidecar instead of a quiet default.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from presentation_job import capacity  # noqa: E402
from presentation_job import model_router  # noqa: E402


# Client-choice doctrine: the catalog's text.strong alias (the router's
# deepseek-v4.1-flash candidate) resolves ONLY from client configuration
# now -- there is no catalog pin to read a spelling from. This file's box
# is a client who configured that model, provider-qualified the way
# openclaw.json spells it; what reaches route["provider"] is still the
# catalog's own provider string for the resolved entry.
os.environ.setdefault("PRESENTATION_MODEL_TEXT_STRONG",
                      "deepseek/deepseek-v4.1-flash")

#: What the CATALOG spells (what reaches route["provider"]).
_ROUTED_SPELLING = model_router.resolve_alias("deepseek-v4.1-flash")["provider"]
#: What the real capacity probe returns (always canonical).
_PROBED_SPELLING = capacity.PROVIDER_DEEPSEEK_DIRECT


# ---------------------------------------------------------------------------
# 0. THE PREMISE, measured rather than asserted from memory: the two sides
#    really do disagree on the shipped table. If a future catalog respelling
#    makes them agree, this test says so instead of letting the rest of the
#    file quietly stop testing anything.
# ---------------------------------------------------------------------------
def test_the_two_sides_really_do_spell_the_provider_differently():
    assert _ROUTED_SPELLING != _PROBED_SPELLING, (
        "the catalog and the capacity probe now agree on the provider "
        "spelling; this file's fixtures no longer reproduce DEFECT 5 -- "
        f"routed={_ROUTED_SPELLING!r} probed={_PROBED_SPELLING!r}")
    assert capacity.normalize_provider(_ROUTED_SPELLING) == \
        capacity.normalize_provider(_PROBED_SPELLING), (
        "both spellings must still fold onto ONE cap-table identity")
