#!/usr/bin/env python3
"""F4 -- the routing stamp probes THE PROVIDER IT WILL DISPATCH TO, and
--declare-capacity declares a provider instead of PARKing the run.

TWO DEFECTS, one root cause: a capacity answer about ONE provider was being
used as the answer about ALL of them.

DEFECT A -- `_routing_stamp` called `capacity.probe()` with no arguments.
`probe()` answers about exactly ONE provider: whichever one detection resolved,
or -- before F1/F2 -- whichever single provider `capacity_override.json`
happened to name. `_routing_stamp` then compares that provider against the
provider the phase actually routes to and, on a mismatch, refuses the width
down to `capacity.DEFAULT_CONSERVATIVE` (3). The refusal is CORRECT for the
question it was asked. The QUESTION was the defect: on a two-provider client
there is no single global answer that is right for both routes, so one provider
is always wrong.

    MEASURED by Fable on this box, 2026-09-07, isolated scratch config dir,
    live profile md5 unchanged before and after:
      * `record_plan_answer('ollama-cloud', '$100/month')` -> `capacity.probe()`
        answers `MEASURED ollama-cloud $100/month available=8`
      * P4-PROMPT routes to deepseek (catalog spelling) -> canonical
        `deepseek-direct` -> providers_match False
      * -> `_refuse_unmeasured_width` -> `measured_capacity` 3, sidecar
        `capacity_width_refused`, with a real 2,500 measurement one keyword
        argument away.

DEFECT B -- `ensure_capacity_override` hard-coded
`{"provider": "deepseek-direct", "max_concurrent": N}`. deepseek-direct joined
the STRUCTURAL cap table on 2026-09-04 (`CAP_TABLE` gained v4-flash=2500 and
v4-pro=500; `NO_CAP_PROVIDERS` shrank to `{'openrouter'}`), and a cap-table
provider declared with no plan hits `capacity._resolve_override` case 2 and
PARKS.

    MEASURED by Fable, scratch dir 2: with exactly that record,
    `capacity.probe()` -> `status=PARKED provider=deepseek-direct plan=None
    available=None autofail=AF-CAPACITY-UNMEASURED`, and
    `dispatcher.resolve_max_workers(...)` -> 3.
    `--declare-capacity 100` -- the flag whose whole job is to WIDEN a run --
    narrowed it to 3.

WHAT THIS FILE DOES NOT CHANGE, asserted here so nobody "tidies" it later:
  * the identity guard stays (a probe that answers about somebody else is still
    refused -- see the two guard tests below);
  * the refusal branch stays for PARKED/UNDETERMINED about the ROUTED provider;
  * `resolve_max_workers` keeps its NO-ARG probe: it sizes the work-order POOL
    that serves every route, and the governor's per-provider `max_inflight`
    bounds any one provider inside that pool.

THE PROBE DOUBLE below implements the AGREED signature
`probe(config_dir=None, *, provider=None, model=None)` (L1's contract). It is
deliberately callable BOTH ways, so the same fixture runs against pristine main
(which calls `probe()`) and against this branch (which calls
`probe(provider=..., model=...)`) -- the difference in outcome is the proof,
not a difference in the fixture. On a capacity build that predates the kwarg
the dispatcher degrades to today's global probe and records
`probe_scope='global-no-arg'` on the stamp; that degradation is pinned by
test_the_global_fallback_is_recorded_never_hidden.

Unit-level: no network, no spend, no deck, no render. Every profile and every
override file lives in a tmp config dir the capacity/profile env points at.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parent.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from presentation_job import capacity  # noqa: E402
from presentation_job import model_router  # noqa: E402
from presentation_job import resource_profile  # noqa: E402


# ---------------------------------------------------------------------------
# rig
# ---------------------------------------------------------------------------
#: A phase whose capability (prompt_authoring) routes to DeepSeek on the
#: shipped catalog, and a phase whose capability (vision_ocr) falls back to
#: Ollama Cloud once deepseek-v4.1-flash is not among the client's wired models.
#: MEASURED against the shipped model_catalog.json on this box 2026-09-07 --
#: test_the_fixture_really_does_split_the_two_routes re-proves it every run
#: instead of trusting this comment.
PHASE_DEEPSEEK = "P4-PROMPT"
PHASE_OLLAMA = "P-TYPO-QC"


def _wired(provider, models):
    return {"provider": provider, "consented": True, "detected": True,
            "presence": True, "wired_models": list(models)}


def _two_provider_profile():
    """A client who owns BOTH providers and has NO measured client ceiling.

    No `concurrency_ceiling` anywhere on purpose: the profile-wide `min()` in
    model_router.measured_client_ceiling is a DIFFERENT defect (Path B, lane
    L2). Leaving the ceiling unmeasured keeps every number in this file
    attributable to the stamp's own probe question and to the operator mode
    ceiling (100), so an L2 regression cannot make an L3 test lie either way."""
    return {
        ".schema_version": 1,
        "providers": {
            "deepseek-direct": _wired("deepseek-direct", ["deepseek-flash"]),
            "ollama-cloud": _wired("ollama-cloud", ["glm-ocr"]),
        },
        "creative_prefs": {}, "consent": {}, "interview": {},
    }


def _env(monkeypatch, tmp_path, profile=None, mode="ultra"):
    cfg = tmp_path / "cfg"
    cfg.mkdir(exist_ok=True)
    monkeypatch.setenv(capacity.CONFIG_DIR_ENV, str(cfg))
    for var in ("PRESENTATION_RESOURCE_PROFILE_DIR",
                "PRESENTATION_RESOURCE_PROFILE",
                "PRESENTATION_MODEL_ROUTER", "PRESENTATION_MODES"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv(model_router.MODE_ENV, raising=False)
    if mode is not None:
        monkeypatch.setenv(model_router.MODE_ENV, mode)
    # Selection, not credentials: the FIX 114 key gate is satisfied for every
    # provider and no real key is ever read.
    monkeypatch.setattr(model_router, "provider_key_resolves", lambda p: True)
    # steps (b)/(c) structurally unreachable, so capacity.detect() answers from
    # the override file or from an explicitly installed detector double only.
    monkeypatch.setattr(capacity, "NINEROUTER_DB", tmp_path / "absent.sqlite")
    monkeypatch.setattr(capacity, "OPENCLAW_CONFIG", tmp_path / "absent.json")
    monkeypatch.setattr(capacity, "HARNESS_SETTINGS_CANDIDATES",
                        (tmp_path / "absent-settings.json",))
    if profile is not None:
        (cfg / resource_profile.PROFILE_FILENAME).write_text(
            json.dumps(profile, indent=2), encoding="utf-8")
    return cfg


# ===========================================================================
# 0. THE PREMISE, measured rather than asserted from memory.
# ===========================================================================


def test_the_fixture_really_does_split_the_two_routes(monkeypatch, tmp_path):
    """If a catalog change ever routes both phases to the same provider, this
    file stops reproducing the defect -- say so, loudly, instead of quietly
    testing nothing."""
    _env(monkeypatch, tmp_path, _two_provider_profile())
    ds = model_router.resolve_route(PHASE_DEEPSEEK, mode="ultra")
    oc = model_router.resolve_route(PHASE_OLLAMA, mode="ultra")
    assert capacity.normalize_provider(ds["route"]["provider"]) == \
        capacity.PROVIDER_DEEPSEEK_DIRECT, ds
    assert capacity.normalize_provider(oc["route"]["provider"]) == \
        capacity.PROVIDER_OLLAMA_CLOUD, oc
    assert ds["route"]["provider"] != oc["route"]["provider"], (
        "both phases now route to the same provider; this file no longer "
        "reproduces the two-provider client F4 was written for")
