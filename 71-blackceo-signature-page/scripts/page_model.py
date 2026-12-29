#!/usr/bin/env python3
"""Can the AI model connected here make a page? Said before the work, in words for the client.

    python3 scripts/page_model.py [--runtime openclaw|claude-nine|claude-code]

Exit 0: go on (nothing to say, or the model is unproven and the client is told so). Exit 1: this model is known to fail.
The list is a record of what was measured, not of what is allowed: a model without a record is never refused. Funnel Studio's
engine/host/page_models.py says the same in the app: change both together, and only after a measurement.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

PROVEN = "deepseek-flash"  # December 24, 2026: written, checked and passed by the look
_FAMILY = re.compile(r"^deepseek-v[\d.]+-(flash|pro)$")  # a provider version tag: deepseek-v4.1-flash -> deepseek-flash
_DATE = re.compile(r"-(?:(?:20)?\d\d-?)?(?:0[1-9]|1[0-2])-?(?:0[1-9]|[12]\d|3[01])$")  # a release date: -20261017, -2026-10-17, -1017
CANNOT = {  # measured the same day
    "deepseek-chat": "in 12 tries its words never passed the page checks",
    "deepseek-pro": "it writes the words, but it cannot see pictures, and every page is looked at before the client gets it",
}
BLIND = ("deepseek-pro",)  # an OpenClaw box can give these a second model that sees


def _family(name):
    """The measured family of a model id: drop a :tag suffix, a release date and a v<digits>. version, keep flash or pro."""
    base = _DATE.sub("", name.split(":", 1)[0])
    match = _FAMILY.match(base)
    return "deepseek-" + match.group(1) if match else base


def connected(runtime, env=None):
    """(the model a worker of this runtime starts with, whether another model sees for it); (None, False) when it cannot be told."""
    env = os.environ if env is None else env
    try:
        if runtime == "openclaw":
            asked = subprocess.run(["openclaw", "models", "status", "--json"], text=True, capture_output=True,
                                   stdin=subprocess.DEVNULL, timeout=60, env=dict(env))
            said = json.loads(asked.stdout)
            return said.get("resolvedDefault") or said.get("defaultModel"), bool(said.get("imageModel"))
        if runtime in ("claude-nine", "claude-code"):
            home = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
            return env.get("ANTHROPIC_MODEL") or json.loads((home / "settings.json").read_text(encoding="utf-8")).get("model"), False
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        pass
    return None, False


def words_for(model, sees=False):
    """(may start, the plain words for the client or None)."""
    if not isinstance(model, str) or not model.strip():
        return True, None
    shown = model.strip().split("[")[0]  # claude-nine writes the window size behind the name
    name = _family(shown.split("/")[-1].lower())
    if name == PROVEN:
        return True, None
    if name in CANNOT and not (sees and name in BLIND):
        return False, (f"The connected AI model, {name}, cannot make a page: {CANNOT[name]}. Connect {PROVEN} as the main model, "
                       "then ask again. With a DeepSeek key only the model name changes.")
    return True, (f"The connected AI model, {shown}, is not proven for pages yet: it may work, or the page may be stopped at the checks "
                  f"after up to half an hour. {PROVEN} is proven.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    in_claude = os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("CLAUDE_SESSION_ID")
    ap.add_argument("--runtime", choices=("openclaw", "claude-nine", "claude-code"), default="claude-nine" if in_claude else "openclaw")
    model, sees = connected(ap.parse_args(argv).runtime)
    may_start, words = words_for(model, sees)
    print(words or (f"The connected AI model, {model}, is proven for pages." if model else "Which AI model is connected could not be read here."))
    return 0 if may_start else 1


if __name__ == "__main__":
    sys.exit(main())
