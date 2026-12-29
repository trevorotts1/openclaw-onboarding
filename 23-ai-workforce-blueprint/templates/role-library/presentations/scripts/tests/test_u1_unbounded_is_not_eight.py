"""U1 -- UNBOUNDED MUST RESOLVE TO THE MODE CEILING, NEVER TO 8.

THE DEFECT (measured on the operator box, 2026-09-07, scratch-redirected
state). `capacity.probe()` is CORRECT: `capacity.NO_CAP_PROVIDERS` is
`{"openrouter"}` (capacity.py:259 -- the operator's 2026-08-18 ruling, "do not
limit someone who brought their own capacity") and an OpenRouter route probes
`MEASURED / available UNBOUNDED`. `dispatcher._routing_stamp` then threw that
reading away:

    if _cap_mod.is_unbounded(available):
        stamp["measured_capacity"] = DEFAULT_MAX_WORKERS      # 8

and because the mode ceiling is applied AFTERWARDS as a `min()`
(`model_router.capped_width`, dispatcher.py `stamp["mode_cap"]`), ultra could
never raise it back. The measured result on pristine `origin/main`
(6b906810527d8d443029b968e52d6e5c149b5516): an OpenRouter route stamped
`measured_capacity 8, capacity_status unbounded-byok` under BOTH ultra
(`min(8, 100)`) and standard (`min(8, 25)`). Since F6 (`1602a5d39`) that one
number is also the width of all nine manifest fan-out phases, so the 8 governed
the entire fan-out surface.

Operator requirement, verbatim: "if I am using OpenRouter I should not be capped
at 8. I should be able to use at least 100 agents in parallel if I'm using
OpenRouter."

THE SECOND CASE, same function. A client with NO PROFILE
(`profile_state == "absent"`) skipped the probe block entirely and kept the same
8 -- EVEN WHEN THE PROBE HAD MEASURED 2,500 for the very provider the dispatcher
was about to use. A real measurement discarded is worse than an unbounded
reading discarded, because a number existed.

THE THIRD CASE. Where capacity genuinely CANNOT be established for the routed
provider, the old code substituted the same silent 8. Operator ruling: "system
need to ask if unclear" -- so it now REFUSES LOUDLY, naming the missing value,
and proceeds at `capacity.DEFAULT_CONSERVATIVE`. 8 is the one number that must
never be fabricated here: it is byte-identical to the operator's DELIBERATE
Ollama reserve (`CAP_TABLE[("ollama-cloud", "$100/month")] = 8` -- consume 8 of a
real ceiling of 10, leave the client 2), so a log line reading "8 workers" on an
OpenRouter run looks like the reserve being honoured when it is really capacity
resolution having failed.

WHAT THIS FILE PROVES, IN BOTH DIRECTIONS -- MEASURED, not asserted. Run against
pristine `origin/main` `6b906810527d8d443029b968e52d6e5c149b5516`'s dispatcher.py
(everything else in the tree identical), this file is **7 failed, 9 passed**;
on the U1 branch it is **16 passed**. The split is deliberate and is named per
test below:

  THE FIX (7 tests -- RED on main, GREEN here). The widths that were 8 now
  resolve to the mode ceiling or to the measurement; the refusal exists and
  names the missing value; the standard axis reaches its own ceiling instead of
  a shared fallback; and an unbounded reading about a DIFFERENT provider stops
  being labelled "unbounded-byok" for this one (on main that mis-attribution is
  live -- it merely happened to hand out the same 8 the correct path did, and
  would now hand out the mode ceiling if it were left alone).

  THE CONTROLS (9 tests -- GREEN on main AND here). These are what stop "the
  fix" from being "return 100 always": the premise constants still differ, the
  state redirect really holds, a genuinely measured small ceiling is NOT
  widened (including the operator's deliberate Ollama 8), the router-absent
  rollback still stamps DEFAULT_MAX_WORKERS byte for byte, economy still runs
  single-file, and every width is still bounded by the unit count.
  A control that goes RED on main would mean this file is measuring the wrong
  thing; each one is marked `CONTROL` in its own name or docstring.

STATE REDIRECTION (binding -- defect B3). Every test here redirects
`capacity.CONFIG_DIR_ENV` at a per-test `tmp_path`, unsets
`PRESENTATION_RESOURCE_PROFILE_DIR`/`PRESENTATION_RESOURCE_PROFILE`, and makes
the 9Router db / OpenClaw config / harness settings structurally unreachable.
`test_the_state_redirection_actually_holds` PROVES the redirect rather than
assuming it: it asserts the resolved profile path and override path both live
under `tmp_path`, so nothing in this file can read or append to the live
`~/.openclaw/state/presentation/resource_profile.json`.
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

#: A provider in NO_CAP_PROVIDERS -- an id that produces the UNBOUNDED
#: sentinel. Through the 2026-09-04 interval it was the only one (that
#: ruling had moved deepseek-direct onto the structural cap table); the
#: owner ruling of 2026-10-15 returned deepseek-direct to the set.
#: test_the_premise_holds proves it by name.
BYOK = capacity.PROVIDER_OPENROUTER
BYOK_MODEL = "z-ai/glm-5.3-flash"          # the catalog's served id for openrouter


def _clear_declared_cache():
    cache = getattr(capacity, "_DECLARED_CACHE", None)
    if isinstance(cache, dict):
        cache.clear()


def _isolate(monkeypatch, tmp_path):
    """No 9Router db, no OpenClaw config, no harness settings, no live profile
    dir -- detection steps (b) and (c) are structurally unreachable, so these
    tests assert on the declared override (a) and the fallthrough (e) alone.
    Same helper shape as tests/test_capacity_detection.py and
    tests/test_f17_new_provider_floor.py."""
    monkeypatch.setattr(capacity, "NINEROUTER_DB", tmp_path / "absent.sqlite")
    monkeypatch.setattr(capacity, "OPENCLAW_CONFIG", tmp_path / "absent.json")
    monkeypatch.setattr(capacity, "HARNESS_SETTINGS_CANDIDATES",
                        (tmp_path / "absent-settings.json",))
    for var in ("PRESENTATION_RESOURCE_PROFILE_DIR",
                "PRESENTATION_RESOURCE_PROFILE",
                "PRESENTATION_DECLARED_PROVIDER_UNCAP",
                "PRESENTATION_MODEL_ROUTER", "PRESENTATION_MODES",
                model_router.MODE_ENV):
        monkeypatch.delenv(var, raising=False)
    # FIX 114's presence-only key gate would park every route on a CI box with
    # no credentials. The router DECIDES here; it never reads a credential, and
    # no network call happens anywhere in this file.
    monkeypatch.setattr(model_router, "provider_key_resolves", lambda p: True)
    _clear_declared_cache()


def _cfg(monkeypatch, tmp_path, *, profile=None, override=None):
    cfg = tmp_path / "cfg"
    cfg.mkdir(exist_ok=True)
    monkeypatch.setenv(capacity.CONFIG_DIR_ENV, str(cfg))
    if profile is not None:
        (cfg / resource_profile.PROFILE_FILENAME).write_text(
            json.dumps(profile, indent=2), encoding="utf-8")
    if override is not None:
        (cfg / capacity.OVERRIDE_FILENAME).write_text(
            json.dumps(override), encoding="utf-8")
    _clear_declared_cache()
    return cfg


def _profile(provider, model, *, ceiling=None):
    """A client profile declaring `provider/model` in the workhorse slot."""
    entry = {"provider": provider, "presence": True, "detected": True,
             "consented": True, "wired_models": [model]}
    if ceiling is not None:
        entry["concurrency_ceiling"] = ceiling
    return {
        ".schema_version": 1,
        "providers": {provider: entry},
        "model_plan": {
            "workhorse": {"provider": provider, "model": model},
            "reasoning": None, "judge": None, "thinking": None,
            "floor_waivers": ["authoring", "prompt_authoring", "cheap_text",
                              "creative_cheap", "speech_text", "reasoning_long"],
            "source": "interview", "declared_at": "2026-09-07T00:00:00+00:00",
        },
        "creative_prefs": {}, "consent": {}, "interview": {},
    }


# ---------------------------------------------------------------------------
# 0. THE PREMISES -- measured, never assumed, so a pass can never be an
#    accident of spelling or of a constant having moved.
# ---------------------------------------------------------------------------


def test_the_state_redirection_actually_holds(monkeypatch, tmp_path):
    """THE INSTRUMENT CHECK. If this fails, every other test in this file is
    reading (and `record_model_plan` could be appending to) the operator's LIVE
    ~/.openclaw/state/presentation/resource_profile.json -- defect B3."""
    _isolate(monkeypatch, tmp_path)
    cfg = _cfg(monkeypatch, tmp_path, profile=_profile(BYOK, BYOK_MODEL),
               override={"provider": BYOK})
    assert capacity.department_config_dir() == cfg
    assert capacity.override_path().parent == cfg
    assert resource_profile.profile_path().parent == cfg
    assert str(tmp_path) in str(resource_profile.profile_path())
    assert ".openclaw" not in str(resource_profile.profile_path())
