#!/usr/bin/env python3
"""Skill 57 credit rule: required = max(estimate x 1.30, 200); live balance reads Skill 74."""
import json
import os
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import preflight_gate as pg

plan = {"images": True}
def run(est, bal):
    cfg = {"probes": {"kieCredits": bal}}
    if est is not None:
        cfg["creditEstimates"] = {"images": est}
    return pg.check_kie_credits(cfg, live=False, plan=plan)

assert run(None, 200) == [] and run(None, 199)            # absolute floor, no estimate
assert run(1000, 1300) == [] and run(1000, 1299)          # estimate x 1.30
assert run(50, 200) == [] and run(50, 199)                # floor still applies
assert pg.KIE_BALANCE_MULTIPLIER == 1.30

# _live_kie_credits: Skill 74 `credits` decides; a fake Kie answer is the only input, no network.
FAKE_74 = r'''
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
body = json.load(open(os.path.join(here, "kie_answer.json")))
if os.environ.get("KIE_API_KEY") != "synthetic-not-a-key" or sys.argv[1:] != ["credits", "--json"]:
    sys.stdout.write("unexpected adapter call")
elif body.get("raw") == "not-json":
    sys.stdout.write("not json")
else:
    code = body.get("code", 200)               # HTTP 200 body code decides; absent = 200
    out = ({"state": "fail", "error": {"code": code, "msg": body.get("msg", "error")}, "data": {}}
           if code != 200 else
           {"state": "success", "data": {"credits": body.get("data")}, "error": None})
    sys.stdout.write(json.dumps(out))
'''

answer_file = None
saved = os.environ.get("KIE_LIVE_ADAPTER_PATH")
try:
    with tempfile.TemporaryDirectory() as d:
        script = os.path.join(d, "kie_live_adapter.py")
        answer_file = os.path.join(d, "kie_answer.json")
        with open(script, "w") as fh:
            fh.write(FAKE_74)
        os.environ["KIE_LIVE_ADAPTER_PATH"] = script
        pg._get_secret = lambda cfg, field, env: "synthetic-not-a-key"

        for body, want in (({"code": 401, "msg": "no access", "data": 5000}, None),
                           ({"code": 402, "data": 5000}, None),
                           ({"code": 200, "msg": "success", "data": 1234}, 1234),
                           ({"data": 777}, 777),        # legacy shape without a code field
                           ({"code": 200, "data": True}, None),   # non-numeric fail-closed
                           ({"code": 200, "data": "9999"}, None),
                           ({"code": 200}, None)):
            with open(answer_file, "w") as fh:
                json.dump(body, fh)
            assert pg._live_kie_credits({}) == want, (body, pg._live_kie_credits({}))
        with open(answer_file, "w") as fh:
            json.dump({"code": 200, "data": 0}, fh)
        assert pg._live_kie_credits({}) == 0
        assert pg.check_kie_credits({}, live=True, plan=plan)   # zero balance blocks the run
        with open(answer_file, "w") as fh:
            json.dump({"raw": "not-json"}, fh)
        assert pg._live_kie_credits({}) is None                 # broken adapter fails closed
        with open(answer_file, "w") as fh:
            json.dump({"code": 401, "data": 99999}, fh)
        assert pg.check_kie_credits({}, live=True, plan=plan)   # unverifiable balance blocks the run
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        assert pg._live_kie_credits({}) is None                 # adapter absent fails closed
finally:
    if saved is None:
        os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
    else:
        os.environ["KIE_LIVE_ADAPTER_PATH"] = saved
print("test_kie_credit_rule: PASS")
