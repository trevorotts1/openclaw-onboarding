#!/usr/bin/env python3
"""B10 (QC4529 round 3): fails if any token-shaped value reaches stdout.

Extracts the shipped _redact from scripts/apply-fleet-standards.sh, runs the
same BEFORE/AFTER dump shape over a synthetic config carrying fake
botToken/password/apiKey values, and asserts none of the fake values (nor any
Telegram-token-shaped string) appears in the printed output.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = (ROOT / "scripts" / "apply-fleet-standards.sh").read_text(encoding="utf-8")
m = re.search(r"def _redact\(obj\):.*?\n(?=print\()", SRC, re.S)
assert m, "_redact not found in apply-fleet-standards.sh"
redact_src = m.group(0).rsplit("print(", 1)[0]

FAKES = {
    "botToken": "123456789:AA" + "F" * 30 + "fakeFAKE1234567890",
    "password": "hunter2-fake-password-value",
    "apiKey": "sk-fake-" + "a" * 40,
    "token": "tok-fake-" + "b" * 32,
    "secret": "shh-fake-secret-value-123456",
}
import json as _json
cfg = {"channels": {"telegram": {"botToken": FAKES["botToken"], "accounts": {"default": {"botToken": FAKES["botToken"]}}},
                    "other": {"password": FAKES["password"], "apiKey": FAKES["apiKey"], "token": FAKES["token"], "secret": FAKES["secret"], "name": "visible-name"}}}
prog = redact_src + "\nimport json\nprint(json.dumps(_redact(" + repr(cfg) + "), indent=2))\n"
out = subprocess.run([sys.executable, "-I", "-c", prog], capture_output=True, text=True)
assert out.returncode == 0, out.stderr
printed = out.stdout
for label, fake in FAKES.items():
    assert fake not in printed, f"B10 FAIL: {label} value reached stdout"
assert not re.search(r"\d{8,12}:[A-Za-z0-9_-]{30,40}", printed), "B10 FAIL: telegram-token shape in stdout"
assert "visible-name" in printed, "non-secret fields must stay visible"
assert printed.count("<redacted>") >= 5, printed
print("B10_OK: no token-shaped value in stdout; non-secret fields visible")
