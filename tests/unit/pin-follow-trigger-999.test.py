#!/usr/bin/env python3
"""Guard: onboarding main pushes must dispatch 999-setup pins-follow.yml."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows" / "pin-follow-trigger-999.yml"


def main() -> int:
    if not WF.is_file():
        print(f"FAIL: {WF} is missing")
        return 1
    text = WF.read_text()
    errors = []
    on_block = re.search(r"^on:\s*\n(.*?)^\S", text + "\nx", re.S | re.M)
    on_text = on_block.group(1) if on_block else ""
    if not re.search(r"^\s{2}push:\s*\n\s{4}branches:\s*\[\s*main\s*\]", on_text, re.M):
        errors.append("workflow does not run on push to main")
    if "-R trevorotts1/999-setup" not in text or "pins-follow.yml" not in text:
        errors.append("workflow does not target trevorotts1/999-setup pins-follow.yml")
    if not re.search(r"gh workflow run pins-follow\.yml\s+-R trevorotts1/999-setup", text):
        errors.append("no 'gh workflow run pins-follow.yml -R trevorotts1/999-setup' step")
    if "secrets.PIN_FOLLOW_DISPATCH_TOKEN" not in text:
        errors.append("dispatch token secret PIN_FOLLOW_DISPATCH_TOKEN not read")
    if not re.search(r'-z "\$\{GH_TOKEN\}"[\s\S]*?::warning::[\s\S]*?exit 0', text):
        errors.append("missing-secret path must warn and exit 0")
    if errors:
        for e in errors:
            print("FAIL:", e)
        return 1
    print("PASS: pin-follow-trigger-999 wiring is intact")
    return 0


if __name__ == "__main__":
    sys.exit(main())
