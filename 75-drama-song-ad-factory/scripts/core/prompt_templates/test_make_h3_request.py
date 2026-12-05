#!/usr/bin/env python3
"""Guard: the H3 request builder is the only supported H3 path.

Asserts the whole chain end to end on the golden fixture: assemble_h3 ->
band PASS -> receipt -> a request object that kie_dispatch's own gates accept
(prompt cap, prompt receipt, model lock family), and that the builder refuses
to substitute another model. A regression that re-caps H3 as Hailuo, drops the
receipt, or silently swaps the model fails here.

Stdlib only, offline, no spend.
Run: python3 scripts/core/prompt_templates/test_make_h3_request.py
"""
from __future__ import annotations
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---

import importlib.util
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(CORE))
FIX = os.path.join(ROOT, "references", "prompt-templates", "fixtures", "h3-specs")
CLI = os.path.join(HERE, "make_h3_request.py")

for p in (CORE, os.path.join(CORE, "kie_dispatch"), HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

FS = []


def check(name, cond, detail=""):
    print(("ok " if cond else "FAIL ") + name + ((" -- %s" % (detail,)) if detail and not cond else ""))
    if not cond:
        FS.append(name)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_make_h3_request():
    spec_path = os.path.join(FIX, "talking-closeup-S07.json")
    chars_path = os.path.join(FIX, "sample-characters.json")
    directory = tempfile.TemporaryDirectory(prefix="s75-h3-contract-")
    out = os.path.join(directory.name, "request.json")

    bindings = {}
    files = {}
    from pathlib import Path
    for role, field, filename in (("start", "first_frame_url", "frame.webp"),
                                  ("end", "last_frame_url", "end.webp")):
        bindings[field] = {"url": "https://example.com/" + filename, "frame_role": role}
        files[role] = Path(directory.name) / (role + "-receipt.json")
        files[role].write_text(json.dumps({"outcome": "ok", "frame_binding": bindings[field]}))
    rc = subprocess.run([sys.executable, CLI, "--spec", spec_path,
                         "--characters", chars_path,
                         "--first-frame-url", "https://example.com/frame.webp",
                         "--last-frame-url", "https://example.com/end.webp",
                         "--start-upload-receipt", str(files["start"]),
                         "--end-upload-receipt", str(files["end"]),
                         "--out", out], capture_output=True, text=True)
    check("1: builder exits 0 on a golden H3 spec", rc.returncode == 0, rc.stdout + rc.stderr)
    req = json.load(open(out)) if os.path.exists(out) else {}
    prompt = (req.get("input") or {}).get("prompt") or ""
    assert req["frame_bindings"] == bindings
    assert {key: req["input"][key] for key in bindings} == {key: binding["url"]
                                                           for key, binding in bindings.items()}

    check("2: model is the canonical H3 id", req.get("model") == "minimax-h3/image-to-video", req.get("model"))
    check("3: prompt is inside the H3 band 5000-6800", 5000 <= len(prompt) <= 6800, len(prompt))
    check("4: request carries a prompt receipt", isinstance(req.get("prompt_receipt"), dict))

    import hashlib
    sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    check("5: receipt sha matches the prompt",
          (req.get("prompt_receipt") or {}).get("prompt_sha256") == sha)

    KD = load("kd_h3_guard", os.path.join(CORE, "kie_dispatch", "kie_dispatch.py"))
    cap_ref, _rows = KD.prompt_cap_rows("minimax-h3/image-to-video", req)
    check("6: H3 prompt cap gate passes", cap_ref is None, cap_ref)
    tpl = KD.prompt_templated_refusal("minimax-h3/image-to-video", req, prompt)
    check("7: prompt receipt gate passes", tpl is None, tpl)

    # 8. The receipt gate still bites when the prompt changes after assembly.
    tampered = json.loads(json.dumps(req))
    tampered["input"]["prompt"] = prompt[:-1] + "X"
    check("8: a changed prompt is refused",
          (KD.prompt_templated_refusal("minimax-h3/image-to-video", tampered,
                                       tampered["input"]["prompt"]) or {}).get("reason_code")
          == "PROMPT_NOT_TEMPLATED")

    # 9. The builder refuses a non-H3 model instead of substituting one.
    spec = json.load(open(spec_path))
    spec["model"] = "hailuo/02-image-to-video-standard"
    bad = os.path.join(directory.name, "bad-spec.json")
    with open(bad, "w") as fh:
        json.dump(spec, fh)
    rc2 = subprocess.run([sys.executable, CLI, "--spec", bad,
                          "--characters", chars_path,
                          "--first-frame-url", "https://example.com/frame.webp",
                          "--out", os.path.join(directory.name, "bad-request.json")], capture_output=True, text=True)
    check("9: a Hailuo model id is refused, never silently used", rc2.returncode == 2, rc2.stdout)

    print()
    if FS:
        print("%d FAILED: %s" % (len(FS), ", ".join(FS)))
        raise SystemExit(1)
    print("ALL PASS")

def test_frames_references_and_resolution():
    """F-PM-4 / F-QM-2 / F-QM-3: end picture, nine references, 2K cap."""
    MHR = load("mhr", CLI)
    FIXD = FIX
    spec = json.load(open(os.path.join(FIXD, "talking-closeup-S07.json")))
    chars = json.load(open(os.path.join(FIXD, "sample-characters.json")))
    u = "https://example.com/frame.webp"
    ok, ref = MHR.build(spec, chars, u)
    check("10: image-to-video refuses without the end anchor", ok is None
          and ref.get("reason_code") == "END_FRAME_URL_MISSING", ref)
    ok, ref = MHR.build(spec, chars, u, last_frame_url="https://example.com/last.webp")
    check("11: the end picture is accepted and emitted",
          ok is not None and (ok.get("input") or {}).get("last_frame_url")
          == "https://example.com/last.webp", ref or (ok or {}).get("input"))
    r2v = dict(spec, model="minimax-h3/reference-to-video")
    refs = ["https://example.com/a.webp", "https://example.com/b.webp"]
    ok, ref = MHR.build(r2v, chars, None, reference_image_urls=refs)
    check("12: reference-to-video carries two selected references, with no padding",
          ok is not None and (ok.get("input") or {}).get("reference_image_urls") == refs,
          ref)
    ok, ref = MHR.build(spec, chars, u, reference_image_urls=refs[:1])
    check("13: references mixed with a frame refuse REFERENCE_MIXED_WITH_FRAMES",
          ok is None and (ref or {}).get("reason_code") == "REFERENCE_MIXED_WITH_FRAMES", ref)
    ok, ref = MHR.build(spec, chars, u, last_frame_url="https://example.com/last.webp", resolution="4K")
    check("14: a plain H3 request above 2K refuses H3_ABOVE_2K",
          ok is None and (ref or {}).get("reason_code") == "H3_ABOVE_2K", ref)
    ok, ref = MHR.build(spec, chars, u, last_frame_url="https://example.com/last.webp", resolution="2K")
    check("15: 2K is allowed", ok is not None
          and (ok.get("input") or {}).get("resolution") == "2K", ref)
    refs = ["https://example.com/ref-%d.webp" % i for i in range(10)]
    ok, ref = MHR.build(r2v, chars, None, reference_image_urls=refs[:9])
    check("16: nine distinct references and no endpoint frames",
          ref is None and ok["input"]["reference_image_urls"] == refs[:9]
          and not {"first_frame_url", "last_frame_url"} & ok["input"].keys(), ref)
    ok, ref = MHR.build(r2v, chars, None, reference_image_urls=refs)
    check("17: ten references are refused, not silently trimmed", ok is None
          and ref.get("reason_code") == "REFERENCE_IMAGE_LIMIT", ref)
    ok, ref = MHR.build(r2v, chars, None, reference_image_urls=[refs[0]] * 2)
    check("18: duplicate refs are refused, not padded", ok is None
          and ref.get("reason_code") == "REFERENCE_IMAGE_DUPLICATE", ref)
    assert not FS, FS


if __name__ == "__main__":
    test_make_h3_request()
    test_frames_references_and_resolution()
