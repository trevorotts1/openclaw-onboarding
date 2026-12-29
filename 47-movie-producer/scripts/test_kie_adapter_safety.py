#!/usr/bin/env python3
"""test_kie_adapter_safety.py - the money and key safety rules of the Skill 47 adapters (fake Skill 74 transport,
no network, no real key):

  1. NO FALLBACK ON AN UNKNOWN OUTCOME. When happywan/video times out (the task may still finish) or its
     createTask answer is lost to a network error, execute() does NOT start a second paid job on veo3_lite and does
     NOT resubmit: it fails with data.needs_repoll and the task id for the Dispatcher to re-poll. A definite
     failure (KIE reported the task failed) still falls back, and a prompt refusal never falls back.
  2. THE KEY GATE WORKS IN A BARE CLONE. With an empty HOME and no shared-utils anywhere (the Docker image and a
     clone), a well-formed key is AVAILABLE, a placeholder is UNAVAILABLE.
  3. THE PROMPT FLOOR (owner rule 12, 07-kie-setup/references/kie-common-rules.md section 12).
     A descriptive prompt below 80 percent of the model maximum is a HARD REJECT with the characters to
     add; 80 to below 95 percent PASSES with a warn-and-expand ADD; 95 percent passes; 101 percent is
     refused with the characters to cut (image and video).

Run:  python3 47-movie-producer/scripts/test_kie_adapter_safety.py      Exit: 0 = all pass.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_kie_adapter_resultjson_decode as base  # noqa: E402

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


def main() -> int:
    base._install_base_tool_stub()
    vid = base._load_module(base.VIDEO_PY, "kie_video_safety")
    img = base._load_module(base.IMAGE_PY, "kie_image_safety")
    tmp = Path(tempfile.mkdtemp(prefix="kie47-safety-"))
    HAPPYWAN = {"prompt": "a calm lake", "output_path": str(tmp / "o.mp4")}
    RUNNING = {"code": 200, "data": {"taskId": "t", "state": "generating"}}

    def transport(prompt: str = "a calm lake"):
        """A fake transport whose declared cap is filled by the fixture prompt it will serve.
        A cap alone is not enough: Skill 74 (F18) also enforces the strict 95% band floor."""
        t = base.FakeKieTransport()
        t.prompt_max = len(prompt)
        return t

    print("== 1. no fallback and no resubmit when the outcome is unknown ==")
    ft = transport()
    ft.record_queue = [RUNNING] * 400   # the task never finishes inside the 30-minute deadline
    tool = base.fresh_tool(vid, "KieVideo", ft)
    res = tool.execute(dict(HAPPYWAN))
    check("happywan timeout: success=False", res.success is False)
    check("happywan timeout: NO veo3_lite fallback job was started", ft.veo_calls == [])
    check("happywan timeout: createTask was sent exactly once (no resubmit)", len(ft.create_calls) == 1)
    check("happywan timeout: the task id is recorded for the Dispatcher to re-poll",
          res.data.get("kie_task_id") == "task-1" and res.data.get("needs_repoll") is True and res.data.get("kie_task_state") == "unresolved",
          detail=str(res.data))
    check("happywan timeout: the error says to re-poll and not to resubmit or switch model",
          "re-poll task task-1" in (res.error or "") and "do not resubmit or switch model" in (res.error or ""), detail=res.error)

    ft = transport()
    tool = base.fresh_tool(vid, "KieVideo", ft)
    ft.create_error = vid._kie_client()[0].KieError("network", "connection reset after send")
    res = tool.execute(dict(HAPPYWAN))
    check("happywan createTask network error: no fallback job, createTask not resent",
          res.success is False and ft.veo_calls == [] and len(ft.create_calls) == 1)
    check("happywan createTask network error: flagged as an unknown createTask outcome (no task id exists)",
          res.data.get("kie_task_state") == "createTask_outcome_unknown" and res.data.get("needs_repoll") is True
          and res.data.get("kie_task_id") is None, detail=str(res.data))

    ft = transport()
    ft.record_queue = [{"code": 200, "data": {"taskId": "a", "state": "fail", "failMsg": "content policy violation"}}]
    res = base.fresh_tool(vid, "KieVideo", ft).execute(dict(HAPPYWAN))
    check("a DEFINITE failure (KIE reported the task failed) still falls back to veo3_lite",
          res.success and res.data["model"] == "veo3_lite" and ft.veo_calls[0].get("model") == "veo3_lite"
          and len(ft.create_calls) == 1 and len(ft.veo_calls) == 1, detail=str(getattr(res, "error", "")))

    ft = transport()
    ft.record_queue = [{"code": 200, "data": {"taskId": "a", "state": "fail", "failMsg": "content policy violation"}}]
    ft.veo_record = {"code": 200, "data": {"successFlag": 0}}   # the fallback itself never finishes
    res = base.fresh_tool(vid, "KieVideo", ft).execute(dict(HAPPYWAN))
    check("a fallback that times out is also unresolved: task id recorded, nothing resubmitted",
          res.success is False and res.data.get("kie_task_id") == "veo-task-1" and res.data.get("needs_repoll") is True
          and len(ft.veo_calls) == 1, detail=str(res.data))

    ft = transport()
    ft.veo_record = {"code": 200, "data": {"successFlag": 0}}
    res = base.fresh_tool(vid, "KieVideo", ft).execute({"prompt": "a calm lake", "model": "veo3_fast", "output_path": str(tmp / "v.mp4")})
    check("direct veo3_fast timeout: unresolved with the task id (no resubmit)",
          res.success is False and res.data.get("kie_task_id") == "veo-task-1" and len(ft.veo_calls) == 1, detail=str(res.data))

    ft = transport()
    ft.record_queue = [RUNNING] * 400
    res = base.fresh_tool(vid, "KieVideo", ft).execute({"prompt": "a calm lake", "model": "bytedance/seedance-1.5-pro", "output_path": str(tmp / "s.mp4")})
    check("seedance is refused before any call: exact retirement sentence, no createTask, no task id",
          res.success is False
          and res.error == "kie_video: bytedance/seedance-1.5-pro is no longer offered by KIE; choose veo3_lite or happywan/video instead."
          and ft.create_calls == [] and ft.calls == [] and res.data.get("kie_task_id") is None, detail=repr(res.error))

    print("== 1b. a LOST createTask answer that is not a socket error is unknown too (gateway 502 page, any 5xx) ==")
    ft = transport()
    ft.create_raw = (502, b"<html><body>502 Bad Gateway</body></html>")
    res = base.fresh_tool(vid, "KieVideo", ft).execute(dict(HAPPYWAN))
    check("createTask HTTP 502 with a non-JSON body: no fallback, createTask sent once, veo never called",
          res.success is False and len(ft.create_calls) == 1 and ft.veo_calls == [], detail=str(res.data))
    check("createTask HTTP 502: needs_repoll with an unknown-outcome state and no task id",
          res.data.get("needs_repoll") is True and res.data.get("kie_task_state") == "createTask_outcome_unknown" and res.data.get("kie_task_id") is None)
    ft = transport()
    ft.create_raw = (200, json.dumps({"code": 503, "msg": "service unavailable"}).encode())
    res = base.fresh_tool(vid, "KieVideo", ft).execute(dict(HAPPYWAN))
    check("createTask body code 503: no fallback, needs_repoll", res.success is False and ft.veo_calls == [] and res.data.get("needs_repoll") is True)
    ft2 = transport()
    ft2.create_raw = (502, b"Bad Gateway")
    res2 = base.fresh_tool(vid, "KieVideo", ft2).execute({"prompt": "a calm lake", "model": "bytedance/seedance-1.5-pro", "output_path": str(tmp / "s2.mp4")})
    check("seedance request with an armed 502 gateway: refused before any call, sent zero times, no repoll flag",
          res2.success is False and ft2.create_calls == [] and ft2.calls == []
          and "is no longer offered by KIE" in (res2.error or "") and not res2.data.get("needs_repoll"),
          detail=repr(res2.error))
    ft = transport()
    ft.veo_raw = (502, b"Bad Gateway")
    res = base.fresh_tool(vid, "KieVideo", ft).execute({"prompt": "a calm lake", "model": "veo3_fast", "output_path": str(tmp / "v2.mp4")})
    check("veo3_fast submit HTTP 502 non-JSON: unresolved, submitted once, no retry",
          res.success is False and len(ft.veo_calls) == 1 and res.data.get("needs_repoll") is True, detail=str(res.data))
    ft = transport()
    ft.record_queue = [{"code": 200, "data": {"taskId": "a", "state": "fail", "failMsg": "content policy violation"}}]
    ft.veo_raw = (502, b"Bad Gateway")
    res = base.fresh_tool(vid, "KieVideo", ft).execute(dict(HAPPYWAN))
    check("a happywan failure then a veo3_fast submit 502: unresolved, the veo job is not resubmitted",
          res.success is False and len(ft.veo_calls) == 1 and res.data.get("needs_repoll") is True)

    print("== 1c. an unexpected client fault (a truncated read) never raises out of execute() ==")
    import http.client
    for name, mod, cls, inputs in (("video", vid, "KieVideo", dict(HAPPYWAN)), ("image", img, "KieImage", {"prompt": "a barn", "output_path": str(tmp / "i.png")})):
        ft = transport(inputs["prompt"])
        ft.schema_error = http.client.IncompleteRead(b"")
        try:
            res = base.fresh_tool(mod, cls, ft).execute(dict(inputs))
            raised = None
        except Exception as exc:  # noqa: BLE001
            res, raised = None, exc
        check(f"{name}: a transport fault while reading the schema returns a failed result, no spend, no exception",
              raised is None and res is not None and res.success is False and ft.create_calls == [] and ft.veo_calls == [], detail=str(raised or getattr(res, "error", "")))
    ft = transport()
    ft.create_error = http.client.IncompleteRead(b"")
    res = base.fresh_tool(vid, "KieVideo", ft).execute(dict(HAPPYWAN))
    check("a truncated read AFTER createTask was sent: unresolved, no fallback, sent once",
          res.success is False and ft.veo_calls == [] and len(ft.create_calls) == 1 and res.data.get("needs_repoll") is True, detail=str(res.data or res.error))

    ft = transport("a barn")
    ft.record_queue = [RUNNING] * 400
    res = base.fresh_tool(img, "KieImage", ft).execute({"prompt": "a barn", "output_path": str(tmp / "slow.png")})
    check("image timeout: failed with the task id recorded for re-polling (parity with video), createTask sent once",
          res.success is False and res.data.get("kie_task_id") == "task-1" and res.data.get("needs_repoll") is True and len(ft.create_calls) == 1, detail=str(res.data))

    print("== 2. the key gate in a bare clone: empty HOME, no shared-utils ==")
    clone = Path(tempfile.mkdtemp(prefix="kie47-bareclone-"))
    (clone / "tools" / "graphics").mkdir(parents=True)
    (clone / "tools" / "video").mkdir(parents=True)
    (clone / "tools" / "graphics" / "kie_image.py").write_text(base.IMAGE_PY.read_text(encoding="utf-8"), encoding="utf-8")
    (clone / "tools" / "video" / "kie_video.py").write_text(base.VIDEO_PY.read_text(encoding="utf-8"), encoding="utf-8")
    empty_home = tempfile.mkdtemp(prefix="kie47-emptyhome-")
    saved = {k: os.environ.get(k) for k in ("HOME", "OPENCLAW_SHARED_UTILS", "KIE_API_KEY")}
    try:
        os.environ["HOME"] = empty_home
        os.environ.pop("OPENCLAW_SHARED_UTILS", None)
        cimg = base._load_module(clone / "tools" / "graphics" / "kie_image.py", "bare_kie_image")
        cvid = base._load_module(clone / "tools" / "video" / "kie_video.py", "bare_kie_video")
        os.environ["KIE_API_KEY"] = base.FIXTURE_KEY
        check("bare clone: a well-formed key makes kie_image AVAILABLE", cimg.KieImage().get_status() == "AVAILABLE")
        check("bare clone: a well-formed key makes kie_video AVAILABLE", cvid.KieVideo().get_status() == "AVAILABLE")
        os.environ["KIE_API_KEY"] = "YOUR_CLIENT_KIE_API_KEY_HERE"
        check("bare clone: the installer placeholder is UNAVAILABLE (image)", cimg.KieImage().get_status() == "UNAVAILABLE")
        check("bare clone: the installer placeholder is UNAVAILABLE (video)", cvid.KieVideo().get_status() == "UNAVAILABLE")
        os.environ["KIE_API_KEY"] = "short"
        check("bare clone: a short key is UNAVAILABLE", cimg.KieImage().get_status() == "UNAVAILABLE")
        os.environ.pop("KIE_API_KEY", None)
        check("bare clone: no key is UNAVAILABLE", cvid.KieVideo().get_status() == "UNAVAILABLE")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    print("== 3. owner rule 12: below 80 percent rejected, 80-95 percent warns and expands, 95 passes, 101 refused ==")
    for name, mod, cls, extra in (("image", img, "KieImage", {}), ("video happywan", vid, "KieVideo", {})):
        def run(n):
            ft = transport()
            ft.prompt_max = 1000   # hard floor 800, 95 percent target 950
            res = base.fresh_tool(mod, cls, ft).execute(dict({"prompt": "x" * n, "output_path": str(tmp / f"{name}{n}.out")}, **extra))
            return res, ft
        res, ft = run(790)
        check(f"{name}: 79 percent is refused with the characters to add and nothing is sent",
              res.success is False and "below the 80 percent floor" in (res.error or "")
              and "ADD at least 10" in (res.error or "")
              and ft.create_calls == [] and ft.veo_calls == [], detail=res.error)
        res, ft = run(800)
        check(f"{name}: exactly 80 percent is accepted and submitted (owner rule 12 warn-and-expand band)",
              res.success is True and len(ft.create_calls) == 1, detail=str(getattr(res, "error", "")))
        res, ft = run(950)
        check(f"{name}: 95 percent passes and is submitted", res.success is True and len(ft.create_calls) == 1, detail=str(getattr(res, "error", "")))
        res, ft = run(1010)
        check(f"{name}: 101 percent is refused with the characters to cut", res.success is False and "CUT exactly 10" in (res.error or "") and ft.create_calls == [])
    for n in (790, 800, 950, 1010):
        ft = transport()
        ft.prompt_max = 1000
        res = base.fresh_tool(vid, "KieVideo", ft).execute({
            "prompt": "x" * n, "model": "bytedance/seedance-1.5-pro", "output_path": str(tmp / f"sd{n}.mp4")})
        check(f"video seedance: {n} chars -> retirement sentence, no prompt-band text, nothing sent",
              res.success is False
              and res.error == "kie_video: bytedance/seedance-1.5-pro is no longer offered by KIE; choose veo3_lite or happywan/video instead."
              and ft.calls == [], detail=repr(res.error))
    ft = transport()
    ft.prompt_max = 1000
    res = base.fresh_tool(vid, "KieVideo", ft).execute({"prompt": "x" * 100, "output_path": str(tmp / "gf.mp4")})
    check("a happywan prompt refused for the floor does NOT fall back to veo3_lite (no way around the rule)",
          res.success is False and ft.veo_calls == [] and ft.create_calls == [], detail=str(ft.veo_calls))

    print("== 4. a per-1M-tokens image model shows price unavailable, never a token price as one picture's price ==")
    # The live registry prices gpt-image-2-6/sunburst-* per 1M tokens (image output 5400 credits / 1M).
    # The manager ruling (2026-12-26 5:28 PM): Skill 47's picture price is "price unavailable" instead of
    # a token-derived number (the old plain preflight quoted 900 credits -> $4.50 per picture).
    ft = base.FakeKieTransport()
    ft.prompt_max = len("a barn")
    tool = base.fresh_tool(img, "KieImage", ft)
    ad = img._new_adapter(os.environ["KIE_API_KEY"], ft, None, None)
    raw_price = ad.cmd_price("gpt-image-2-6/sunburst-text-to-image")
    check("fixture: the live-registry price text is per-1m-tokens (the unit-change trap is live)",
          raw_price.get("state") != "fail" and (raw_price.get("data") or {}).get("unit") == "per-1m-tokens",
          detail=str(raw_price.get("data") or raw_price.get("error")))
    res = tool.execute({"prompt": "a barn", "output_path": str(tmp / "price.png")})
    check("image run succeeds (price unavailable is reported, the run proceeds)", res.success is True,
          detail=str(getattr(res, "error", "")))
    check("no token-derived number is quoted as the price of one picture (900cr/$4.50 and 5400cr/$27 both absent)",
          getattr(res, "cost_usd", "missing") is None
          and "900" not in str(res.data.get("warnings")) and "5400" not in str(res.data.get("warnings"))
          and "4.5" not in str(res.data.get("warnings")), detail=f"cost_usd={getattr(res, 'cost_usd', None)!r}")
    check("the result says price unavailable for this model and its unit",
          any("price unavailable" in w and "per-1m-tokens" in w and "not per picture" in w
              for w in (res.data.get("warnings") or [])), detail=str(res.data.get("warnings")))
    ft2 = base.FakeKieTransport()
    ft2.prompt_max = len("a barn")
    ft2.balance = 500   # far below the 7020-credit token demand, above any per-picture price
    res2 = base.fresh_tool(img, "KieImage", ft2).execute({"prompt": "a barn", "output_path": str(tmp / "price2.png")})
    check("a 500-credit balance is not blocked by a token-derived preflight demand",
          res2.success is True and len(ft2.create_calls) == 1, detail=str(getattr(res2, "error", "")))

    print("== 5. veo3 / veo3_fast are retired: they run as veo3_lite and the output says so ==")
    enum = vid.KieVideo.input_schema["properties"]["model"]["enum"]
    check("model option list offers veo3_lite, not the retired veo3 / veo3_fast",
          "veo3_lite" in enum and "veo3" not in enum and "veo3_fast" not in enum, detail=str(enum))
    for retired in ("veo3_fast", "veo3"):
        ft = transport()
        res = base.fresh_tool(vid, "KieVideo", ft).execute({"prompt": "a calm lake", "model": retired,
                                                            "output_path": str(tmp / ("r-%s.mp4" % retired))})
        notice = " ".join(res.data.get("warnings") or [])
        check(f"{retired}: runs as veo3_lite (request body and result model)",
              res.success and res.data.get("model") == "veo3_lite" and ft.veo_calls and ft.veo_calls[0].get("model") == "veo3_lite",
              detail=str(getattr(res, "error", "")))
        check(f"{retired}: output carries a plain-sentence notice of the swap",
              retired in notice and "no longer available" in notice and "veo3_lite" in notice, detail=notice)
    ft = transport()
    ft.record_queue = [{"code": 200, "data": {"taskId": "a", "state": "fail", "failMsg": "content policy violation"}}]
    res = base.fresh_tool(vid, "KieVideo", ft).execute(dict(HAPPYWAN))
    check("happywan fallback runs veo3_lite and says so in the output",
          res.success and res.data.get("model") == "veo3_lite" and ft.veo_calls[0].get("model") == "veo3_lite"
          and any("falling back to veo3_lite" in w for w in (res.data.get("warnings") or [])),
          detail=str(res.data.get("warnings")))

    print("== 6. HappyWan: what is really sent (owner order 2026-12-29: 480P by default, 720P at most) ==")
    pic = "https://fixtures.example/org-chart.png"
    base_body = {"prompt": "a calm lake", "duration": 8, "aspect_ratio": "16:9", "resolution": "480P", "audio": True}
    for label, asked, want in (
            ("nothing chosen", {}, {}),
            ("480p", {"resolution": "480p"}, {}),
            ("720p", {"resolution": "720p"}, {"resolution": "720P"}),
            ("1080p", {"resolution": "1080p"}, {"resolution": "720P"}),
            ("4K", {"resolution": "4K"}, {"resolution": "720P"}),
            ("an unknown size", {"resolution": "huge"}, {}),
            ("20 seconds, 1:1, no sound", {"duration": "20", "aspect_ratio": "1:1", "generate_audio": False},
             {"duration": 20, "aspect_ratio": "1:1", "audio": False}),
            ("a length outside 2-45", {"duration": "60"}, {}),
            ("pictures", {"image_urls": [pic]}, {"reference_image_urls": [pic]})):
        ft = transport()
        res = base.fresh_tool(vid, "KieVideo", ft).execute(dict(HAPPYWAN, **asked))
        check(f"asked {label}: the body is exactly HappyWan's fields",
              res.success and ft.create_calls == [{"model": "happywan/video", "input": dict(base_body, **want)}],
              detail=f"{ft.create_calls} {getattr(res, 'error', '')}")
        check(f"asked {label}: a size above 720p is cut with a notice, otherwise no notice",
              any("720P at most" in w for w in res.data["warnings"]) == (label in ("1080p", "4K")), detail=str(res.data["warnings"]))
    for old in ("gemini-omni-video", "kie-gemini-omni-video", "google/gemini-omni-flash-1-2", "Gemini Omni"):
        ft = transport()
        res = base.fresh_tool(vid, "KieVideo", ft).execute(dict(HAPPYWAN, model=old))
        check(f"an old saved setting '{old}' runs as happywan/video and says so",
              res.success and res.data["model"] == "happywan/video" and ft.create_calls[0]["model"] == "happywan/video"
              and any(old in w and "happywan/video" in w for w in res.data["warnings"]), detail=str(getattr(res, "error", "")))
    ft = transport()
    ft.record_queue = [{"code": 200, "data": {"taskId": "a", "state": "fail", "failMsg": "content policy violation"}}]
    res = base.fresh_tool(vid, "KieVideo", ft).execute(dict(HAPPYWAN, aspect_ratio="1:1"))
    check("the veo3_lite fallback gets a shape it takes (1:1 becomes 16:9) and reports it",
          res.success and ft.veo_calls[0]["aspect_ratio"] == "16:9" and res.data["aspect_ratio"] == "16:9" and res.data["resolution"] == "")

    print("== 7. HappyWan's price is the listed one for the size and length sent, times 1.30 ==")
    registry = json.loads((base.REPO_ROOT / "74-kie-live-adapter" / "references" / "kie-model-registry.json").read_text(encoding="utf-8"))
    listed = next(m for m in registry["models"] if m["id"] == "happywan/video")
    row = [{"model": "happywan/video", "taskType": listed["taskType"], "pricingDesc": listed["pricing"]["raw"]}]
    for size, balance, runs in (("480p", 104, True), ("480p", 103, False), ("720p", 208, True), ("720p", 207, False)):
        ft = transport()
        ft.catalog, ft.balance = row, balance
        res = base.fresh_tool(vid, "KieVideo", ft).execute(dict(HAPPYWAN, resolution=size))
        check(f"8 seconds at {size} with {balance} credits: {'runs' if runs else 'refused before anything is sent'}",
              res.success is runs and len(ft.create_calls) == int(runs) and ft.veo_calls == []
              and (runs or "insufficient_credits" in res.error), detail=str(getattr(res, "error", "")))
        if runs:
            check(f"8 seconds at {size}: the cost reported is the listed one", res.cost_usd == {"480p": 0.4, "720p": 0.8}[size],
                  detail=str(res.cost_usd))
    for size, usd in ((None, 0.4), ("720p", 0.8), ("1080p", 0.8)):
        est = vid.KieVideo().estimate_cost({"duration": "8", "resolution": size})
        check(f"the estimate for 8 seconds, asked {size}, is ${usd}", est == usd, detail=str(est))

    print("== 8. every field and value sent is one the KIE list has for HappyWan ==")
    ft = transport()
    base.fresh_tool(vid, "KieVideo", ft).execute(dict(HAPPYWAN, image_urls=[pic], resolution="720p", aspect_ratio="9:16"))
    fields, types = listed["input_fields"], {"string": str, "integer": int, "boolean": bool, "array": list}
    sent = ft.create_calls[0]["input"]
    check("names, types and allowed values match", sent and all(
        k in fields and type(v) is types[fields[k]["type"]] and v in fields[k].get("enum", [v]) for k, v in sent.items()), detail=str(sent))

    print(f"\n{_PASS} passed, {_FAIL} failed")
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
