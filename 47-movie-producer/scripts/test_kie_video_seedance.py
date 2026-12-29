#!/usr/bin/env python3
"""test_kie_video_seedance.py — KIE retired bytedance/seedance-1.5-pro (absent from
the 2026-12-26 live list). Skill 47's kie_video.py refuses any request naming a
seedance model with one plain sentence naming the live options (veo3_lite or
happywan/video): nothing is sent, no task is created and no clip is written.

WHAT THIS TEST PROVES (no network, no KIE_API_KEY, AGPLv3-safe — tools.base_tool is
stubbed so the adapter imports standalone, same harness pattern as
test_kie_adapter_resultjson_decode.py):

  1. The model option list offers the live models and does NOT advertise the
     retired bytedance/seedance-1.5-pro.
  2. A seedance request (any slug containing 'seedance') is refused with the
     exact plain sentence naming veo3_lite or happywan/video; nothing is sent
     (no schema/catalog/credit/createTask/veo HTTP call), result.data is empty and
     no output file is written.
  3. The refusal comes before prompt-length validation and before any createTask
     exception path: even an over-limit prompt or an armed network fault gets the
     refusal sentence and makes no HTTP call.
  4. The retired helper constants/functions that remain in kie_video.py still
     behave as their unit tests describe (kept so a stale helper fails here).
  5. Live-model paths still work through Skill 74: happywan/video transient
     image-fetch retry, non-transient fallback to veo3_lite, an over-limit prompt
     refused with the exact CUT count, and a real credit shortfall blocking
     before createTask.

Run:  python3 47-movie-producer/scripts/test_kie_video_seedance.py
Exit: 0 = all pass; 1 = a failure.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import types
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_kie_adapter_resultjson_decode as base  # noqa: E402  (shared FakeKieTransport + fresh_tool)

# execute() reads KIE_API_KEY from the environment (a synthetic high-entropy fixture, never a real
# credential; set by fresh_tool). Every HTTP call in this file goes to the FakeKieTransport.

REPO_ROOT = Path(__file__).resolve().parents[2]
VIDEO_PY = REPO_ROOT / "47-movie-producer" / "kie-adapters" / "tools" / "video" / "kie_video.py"

RESULT_URL = "https://tempfile.aiquickdraw.com/s/fixture-seedance-result-12345.mp4"
FIRST_FRAME_URL = "https://fixtures.example/scene-12-first-frame.png"
LAST_FRAME_URL = "https://fixtures.example/scene-13-first-frame.png"


# ---------------------------------------------------------------------------
# Stub tools.base_tool so the adapter imports without OpenMontage present.
# ---------------------------------------------------------------------------
def _install_base_tool_stub() -> None:
    if "tools" not in sys.modules:
        sys.modules["tools"] = types.ModuleType("tools")
    bt = types.ModuleType("tools.base_tool")

    class BaseTool:
        pass

    class ToolResult:
        def __init__(self, success=False, error=None, data=None, **kw):
            self.success = success
            self.error = error
            self.data = data or {}
            for k, v in kw.items():
                setattr(self, k, v)

    class _Enum:
        def __getattr__(self, name):
            return name

    class _Profile:
        def __init__(self, *a, **k):
            pass

    bt.BaseTool = BaseTool
    bt.ToolResult = ToolResult
    bt.Determinism = _Enum()
    bt.ExecutionMode = _Enum()
    bt.ResourceProfile = _Profile
    bt.RetryPolicy = _Profile
    bt.ToolRuntime = _Enum()
    bt.ToolStability = _Enum()
    bt.ToolStatus = _Enum()
    bt.ToolTier = _Enum()
    sys.modules["tools.base_tool"] = bt


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


_PASS = 0
_FAIL = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global _PASS, _FAIL
    if cond:
        _PASS += 1
        print(f"  PASS  {label}")
    else:
        _FAIL += 1
        print(f"  FAIL  {label}  {detail}")


# ---------------------------------------------------------------------------
# Fake requests transport
# ---------------------------------------------------------------------------
class _FakeResp:
    def __init__(self, payload: dict, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise AssertionError(f"unexpected HTTP {self.status_code}")


def _seedance_recordinfo_success() -> dict:
    return {
        "code": 200,
        "msg": "success",
        "data": {
            "taskId": "fixture-task-seedance",
            "state": "success",
            "resultJson": json.dumps({"resultUrls": [RESULT_URL]}),
        },
    }


def _seedance_recordinfo_failed() -> dict:
    return {
        "code": 200,
        "msg": "ok",
        "data": {
            "taskId": "fixture-task-seedance-fail",
            "state": "fail",
            "failMsg": "content policy violation",
        },
    }


def main() -> int:
    _install_base_tool_stub()
    vid = _load_module(VIDEO_PY, "kie_video_seedance_under_test")
    KieVideo = vid.KieVideo
    instance = KieVideo()

    print("== module-level Seedance constants ==")
    check("_SEEDANCE_MODEL is the exact Kie wire slug",
          vid._SEEDANCE_MODEL == "bytedance/seedance-1.5-pro")
    check("_SEEDANCE_VALID_DURATIONS == {4,8,12}",
          vid._SEEDANCE_VALID_DURATIONS == {"4", "8", "12"})
    check("_SEEDANCE_VALID_RESOLUTIONS == {480p,720p,1080p}",
          vid._SEEDANCE_VALID_RESOLUTIONS == {"480p", "720p", "1080p"})
    check("_SEEDANCE_VALID_ASPECT_RATIOS == the 6-value Kie set",
          vid._SEEDANCE_VALID_ASPECT_RATIOS == {"1:1", "4:3", "3:4", "16:9", "9:16", "21:9"})
    check("model enum offers the live options and does NOT advertise retired Seedance",
          "veo3_lite" in KieVideo.input_schema["properties"]["model"]["enum"]
          and "happywan/video" in KieVideo.input_schema["properties"]["model"]["enum"]
          and vid._SEEDANCE_MODEL not in KieVideo.input_schema["properties"]["model"]["enum"])

    print("== _snap_duration (Seedance: 4/8/12, snapped to NEAREST not the veo set) ==")
    check("valid '4' passes through", instance._snap_duration("4", vid._SEEDANCE_MODEL) == "4")
    check("valid '8' passes through", instance._snap_duration("8", vid._SEEDANCE_MODEL) == "8")
    check("valid '12' passes through", instance._snap_duration("12", vid._SEEDANCE_MODEL) == "12")
    check("invalid '6' snaps to '8' (nearest)", instance._snap_duration("6", vid._SEEDANCE_MODEL) == "8")
    check("invalid '2' snaps to '4' (nearest)", instance._snap_duration("2", vid._SEEDANCE_MODEL) == "4")
    check("invalid '99' snaps to '12' (nearest)", instance._snap_duration("99", vid._SEEDANCE_MODEL) == "12")
    check("non-numeric snaps to default '8'", instance._snap_duration("bogus", vid._SEEDANCE_MODEL) == "8")
    check("happywan/video path unaffected by Seedance branch",
          instance._snap_duration("6", "happywan/video") == "6")

    print("== _snap_aspect (Seedance's WIDER set must not be clamped to 16:9/9:16) ==")
    for ratio in ("1:1", "4:3", "3:4", "16:9", "9:16", "21:9"):
        check(f"Seedance accepts '{ratio}' as-is",
              instance._snap_aspect(ratio, vid._SEEDANCE_MODEL) == ratio)
    check("Seedance invalid ratio snaps to 16:9",
          instance._snap_aspect("bogus", vid._SEEDANCE_MODEL) == "16:9")
    check("veo3_lite still rejects '21:9' (snaps to 16:9): narrower set unaffected",
          instance._snap_aspect("21:9", "veo3_lite") == "16:9")
    check("happywan/video accepts '9:16', '21:9' and 'adaptive', and snaps an unknown shape to 16:9",
          [instance._snap_aspect(a, "happywan/video") for a in ("9:16", "21:9", "adaptive", "5:4")] == ["9:16", "21:9", "adaptive", "16:9"])

    print("== _snap_resolution ==")
    for res in ("480p", "720p", "1080p"):
        check(f"resolution '{res}' accepted as-is", instance._snap_resolution(res) == res)
    check("invalid resolution snaps to default 720p", instance._snap_resolution("4K") == "720p")

    print("== _resolve_input_urls (order-preserving, capped at 2, filters bad entries) ==")
    check("empty/missing input_urls -> []", instance._resolve_input_urls({}) == [])
    check("single valid URL preserved",
          instance._resolve_input_urls({"input_urls": [FIRST_FRAME_URL]}) == [FIRST_FRAME_URL])
    two = instance._resolve_input_urls({"input_urls": [FIRST_FRAME_URL, LAST_FRAME_URL]})
    check("two valid URLs preserved IN ORDER (first, then last)",
          two == [FIRST_FRAME_URL, LAST_FRAME_URL], detail=f"got {two!r}")
    capped = instance._resolve_input_urls({"input_urls": [FIRST_FRAME_URL, LAST_FRAME_URL, "https://extra.example/x.png"]})
    check("a 3rd URL is dropped (capped at 2)", capped == [FIRST_FRAME_URL, LAST_FRAME_URL])
    filtered = instance._resolve_input_urls({"input_urls": ["not-a-url", FIRST_FRAME_URL, 42, LAST_FRAME_URL]})
    check("non-http(s)/non-string entries are skipped, valid ones kept in relative order",
          filtered == [FIRST_FRAME_URL, LAST_FRAME_URL], detail=f"got {filtered!r}")

    print("== execute() through Skill 74: a Seedance request is refused with one plain sentence; nothing is sent ==")
    tmp = Path(tempfile.mkdtemp(prefix="kie47-seedance-"))
    prompt = "A serene beach at sunset, waves crashing gently, palm trees swaying"
    ft = base.FakeKieTransport()
    ft.prompt_max = len(prompt)   # this fixture fills the cap it declares, so the 95% band floor holds
    tool = base.fresh_tool(vid, "KieVideo", ft)
    result_tool = tool.execute({
        "prompt": prompt,
        "model": "bytedance/seedance-1.5-pro",
        "input_urls": [FIRST_FRAME_URL, LAST_FRAME_URL],
        "aspect_ratio": "21:9",
        "resolution": "1080p",
        "duration": "12",
        "generate_audio": True,
        "output_path": str(tmp / "clip.mp4"),
    })
    expected_refusal = "kie_video: bytedance/seedance-1.5-pro is no longer offered by KIE; choose veo3_lite or happywan/video instead."
    check("execute() is refused with the exact plain sentence naming veo3_lite and happywan/video",
          result_tool.success is False and result_tool.error == expected_refusal, detail=repr(result_tool.error))
    check("nothing is sent: zero HTTP calls of any kind (no schema, catalog, credit, createTask or veo)",
          ft.calls == [] and ft.create_calls == [] and ft.veo_calls == [], detail=str(ft.calls))
    check("no result data and no clip written to output_path",
          result_tool.data == {} and not (tmp / "clip.mp4").exists(), detail=str(result_tool.data))

    for slug in ("bytedance/seedance-2-5", "bytedance/seedance-2-mini", "seedance-1.5-pro"):
        ft = base.FakeKieTransport()
        r = base.fresh_tool(vid, "KieVideo", ft).execute({"prompt": "a calm lake", "model": slug, "output_path": str(tmp / "x.mp4")})
        check(f"any seedance slug ({slug}) is refused naming the requested slug and sends nothing",
              r.success is False and r.error == f"kie_video: {slug} is no longer offered by KIE; choose veo3_lite or happywan/video instead."
              and ft.calls == [] and r.data == {}, detail=repr(r.error))

    ft = base.FakeKieTransport()
    ft.prompt_max = 60   # 90 chars is over the cap, yet the refusal must come before prompt validation
    res_over = base.fresh_tool(vid, "KieVideo", ft).execute({
        "prompt": "x" * 90, "model": "bytedance/seedance-1.5-pro", "output_path": str(tmp / "l.mp4")})
    check("the refusal precedes prompt-length validation (no CUT text, no HTTP)",
          res_over.success is False and res_over.error == expected_refusal and "CUT" not in (res_over.error or "") and ft.calls == [],
          detail=repr(res_over.error))
    ft = base.FakeKieTransport()
    ft.prompt_max = 1000   # below the 80 percent floor, yet still only the retirement sentence
    res_floor = base.fresh_tool(vid, "KieVideo", ft).execute({
        "prompt": "x" * 790, "model": "bytedance/seedance-1.5-pro", "output_path": str(tmp / "fl.mp4")})
    check("the refusal precedes the prompt floor check (no 'below the 80 percent floor', no HTTP)",
          res_floor.success is False and res_floor.error == expected_refusal and "80 percent" not in (res_floor.error or "")
          and ft.calls == [], detail=repr(res_floor.error))
    ft = base.FakeKieTransport()
    ft.prompt_max = len(prompt)
    err_tool = base.fresh_tool(vid, "KieVideo", ft)
    ft.create_error = vid._kie_client()[0].KieError("network", "simulated network failure")
    res_err = err_tool.execute({"prompt": prompt, "model": "bytedance/seedance-1.5-pro", "output_path": str(tmp / "e.mp4")})
    check("armed createTask fault is never reached: refusal sentence, zero createTask calls",
          res_err.success is False and res_err.error == expected_refusal and ft.create_calls == [] and ft.calls == [],
          detail=repr(res_err.error))

    print("== live model happywan/video: prompt length comes from Skill 74 (live schema / prompt-budget) ==")
    ft = base.FakeKieTransport()
    ft.prompt_max = 60
    ft.input_props = {"happywan/video": {}}
    res_long = base.fresh_tool(vid, "KieVideo", ft).execute({
        "prompt": "x" * 90, "model": "happywan/video", "output_path": str(tmp / "l2.mp4")})
    check("a prompt over the schema maximum is refused with the exact characters to CUT",
          res_long.success is False and "CUT exactly 30" in (res_long.error or ""), detail=res_long.error)
    check("no createTask and no veo job for the over-long prompt", ft.create_calls == [] and ft.veo_calls == [])

    print("== execute() surfaces a submit-time exception as a failed ToolResult (no crash), createTask not resent ==")
    ft = base.FakeKieTransport()
    prompt = "A valid prompt long enough to pass the floor"
    ft.prompt_max = len(prompt)
    err_tool = base.fresh_tool(vid, "KieVideo", ft)
    ft.create_error = vid._kie_client()[0].KieError("network", "simulated network failure")
    res_err = err_tool.execute({
        "prompt": prompt, "model": "happywan/video"})
    check("submit failure surfaces as success=False, outcome unknown, no veo fallback",
          res_err.success is False and res_err.data.get("kie_task_state") == "createTask_outcome_unknown"
          and res_err.data.get("needs_repoll") is True and ft.veo_calls == [], detail=str(res_err.data))
    check("submit failure error text attributes happywan/video and says not to switch model",
          "happywan/video" in (res_err.error or "") and "do not switch model" in (res_err.error or ""), detail=res_err.error)
    check("createTask was sent exactly once (never retried after a network error)", len(ft.create_calls) == 1)

    print("== happywan/video: transient image-fetch -> one retry; other failure -> veo3_lite fallback ==")
    ft = base.FakeKieTransport()
    ft.prompt_max = len("a calm lake")
    ft.record_queue = [{"code": 200, "data": {"taskId": "a", "state": "fail", "failMsg": "image fetch failed"}}]
    res_retry = base.fresh_tool(vid, "KieVideo", ft).execute({"prompt": "a calm lake", "output_path": str(tmp / "g1.mp4")})
    check("transient image-fetch failure is retried once and then succeeds on happywan/video",
          res_retry.success and res_retry.data["model"] == "happywan/video" and len(ft.create_calls) == 2 and not ft.veo_calls,
          detail=str(getattr(res_retry, "error", "")))
    ft = base.FakeKieTransport()
    ft.prompt_max = len("a calm lake")
    ft.record_queue = [{"code": 200, "data": {"taskId": "a", "state": "fail", "failMsg": "content policy violation"}}]
    res_fb = base.fresh_tool(vid, "KieVideo", ft).execute({"prompt": "a calm lake", "output_path": str(tmp / "g2.mp4")})
    check("a non-transient happywan failure is NOT resubmitted (one createTask) and falls back to veo3_lite",
          res_fb.success and res_fb.data["model"] == "veo3_lite" and len(ft.create_calls) == 1 and len(ft.veo_calls) == 1,
          detail=str(getattr(res_fb, "error", "")))

    print("== credit preflight: a real shortfall blocks before createTask ==")
    ft = base.FakeKieTransport()
    prompt = "A boy rides a bike at sunset"
    ft.prompt_max = len(prompt)
    ft.catalog = [{"model": "happywan/video", "taskType": ["Text to Video"], "pricingDesc": "A 5-second video costs 160 credits"}]
    ft.balance = 100
    res_broke = base.fresh_tool(vid, "KieVideo", ft).execute({"prompt": prompt, "model": "happywan/video"})
    check("insufficient credits -> refused, no createTask, no veo job",
          res_broke.success is False and ft.create_calls == [] and ft.veo_calls == []
          and "insufficient_credits" in (res_broke.error or ""), detail=res_broke.error)

    print(f"\n{_PASS} passed, {_FAIL} failed")
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
