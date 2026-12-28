#!/usr/bin/env python3
"""test_smoke_kie74.py -- the Anthology daily smoke test reads the Kie balance from Skill 74.

A fake Skill 74 CLI (temp dir, no network, no key) answers `credits --json`; the scripted
opener stands in for the other providers and records whether the direct Kie URL was hit.
The direct GET stays the fallback when Skill 74 cannot answer.

Run: python3 -m pytest 59-anthology-engine/tests/test_smoke_kie74.py -q
"""
import importlib.util
import json
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent

FAKE_74 = r'''
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "calls.log"), "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
if len(sys.argv) > 1 and sys.argv[1] == "credits":
    sys.stdout.write(open(os.path.join(here, "answer.json")).read())
else:
    sys.stdout.write(json.dumps({"state": "fail", "error": {"code": "unexpected", "msg": "unexpected call"}}))
'''

KIE_URL = "https://api.kie.ai/api/v1/chat/credit"


def _load():
    spec = importlib.util.spec_from_file_location(
        "smoke_test_under_test", SKILL_DIR / "scripts" / "anthology-smoke-test.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _opener(urls, kie=(200, b'{"code":200,"data":50}')):
    def opener(method, url, headers):
        urls.append(url)
        if "ollama.com/api/tags" in url:
            return 200, b'{"models":[{"name":"m"}]}'
        if "openrouter.ai/api/v1/key" in url:
            return 200, b'{"data":{"limit":null,"limit_remaining":null}}'
        if "generativelanguage.googleapis.com" in url:
            return 200, b'{"models":[{"name":"m"}]}'
        if "api.kie.ai" in url:
            return kie
        return 500, b"{}"
    return opener


def _setup(tmp_path):
    script = tmp_path / "kie_live_adapter.py"
    script.write_text(FAKE_74, encoding="utf-8")
    env = {"OLLAMA_API_KEY": "x", "OPENROUTER_API_KEY": "x", "GOOGLE_API_KEY": "x",
           "KIE_API_KEY": "x", "KIE_LIVE_ADAPTER_PATH": str(script)}
    return script, env


def test_kie_probe_reads_skill74_credits_and_maps_its_answers(tmp_path):
    script, env = _setup(tmp_path)
    mod = _load()
    cases = [
        ({"state": "success", "data": {"credits": 42}, "error": None},
         mod.EX_OK, mod.R_OK, "credit remaining"),
        ({"state": "success", "data": {"credits": 0}, "error": None},
         mod.EX_UNFUNDED, mod.R_UNFUNDED, "credit balance zero"),
        ({"state": "fail", "data": {}, "error": {"code": 402, "msg": "insufficient credits"}},
         mod.EX_UNFUNDED, mod.R_UNFUNDED, "insufficient credits (402)"),
        ({"state": "fail", "data": {}, "error": {"code": 401, "msg": "key rejected"}},
         mod.EX_UNFUNDED, mod.R_UNAUTHORIZED, "key rejected (401)"),
        ({"state": "fail", "data": {}, "error": {"code": "network", "msg": "down"}},
         mod.EX_UNFUNDED, mod.R_UNREACHABLE, "transport failure"),
    ]
    for answer, rc_exp, result_exp, detail_exp in cases:
        (tmp_path / "answer.json").write_text(json.dumps(answer), encoding="utf-8")
        urls = []
        rc, rep = mod.run_smoke(opener=_opener(urls), environ=env, age=False,
                                do_alert=False, reconcile=False, sweep_stale=False)
        row = next(r for r in rep["providers"] if r["provider"] == "kie")
        assert (rc, row["result"], row["detail"]) == (rc_exp, result_exp, detail_exp), (answer, row)
        assert row["endpoint"] == KIE_URL
        assert not any("api.kie.ai" in u for u in urls), urls
    calls = [json.loads(line) for line in (tmp_path / "calls.log").read_text().splitlines()]
    assert calls and all(c == ["credits", "--json"] for c in calls), calls


def test_kie_probe_falls_back_to_direct_get_when_skill74_cannot_answer(tmp_path):
    _script, env = _setup(tmp_path)
    (tmp_path / "answer.json").write_text("not json", encoding="utf-8")
    mod = _load()
    urls = []
    rc, rep = mod.run_smoke(opener=_opener(urls), environ=env, age=False,
                            do_alert=False, reconcile=False, sweep_stale=False)
    row = next(r for r in rep["providers"] if r["provider"] == "kie")
    assert rc == mod.EX_OK and row["result"] == mod.R_OK and row["detail"] == "credit remaining"
    assert any("api.kie.ai" in u for u in urls), urls
