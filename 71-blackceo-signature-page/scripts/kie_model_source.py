#!/usr/bin/env python3
"""Skill 71's default KIE image model ids come from Skill 74's one model list, not a local copy.

Skill 74 generates one model list from KIE's live catalog,
74-kie-live-adapter/references/kie-model-registry.json (`scripts/build_model_registry.py`).
The default GPT Image model is read from that list: the newest GPT Image generation
(07-kie-setup/references/kie-common-rules.md rule 13) in the Sunburst variant (AGENTS.md
N43; never flare) with a readable schema -- the same answer Skill 74
`latest-family --family gpt-image` gives. `KIE_LIVE_REGISTRY` overrides the list path,
the same env var Skill 74's own Adapter.registry() reads.

When the list cannot be read (absent, unreadable, or no matching row) the pinned fallback
is returned: the default never changes on a read failure and no model id is ever invented.

Stdlib only. Never raises. Never reads a key.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

FAMILY = "gpt-image"
VARIANT = "sunburst"  # AGENTS.md N43: the GPT Image default is Sunburst, never flare
# Today's default (also Skill 74's PINNED_DEFAULTS); the value before Skill 74 answers.
PINNED = {"Text to Image": "gpt-image-2-6/sunburst-text-to-image",
          "Image to Image": "gpt-image-2-6/sunburst-image-to-image"}

def registry_path():
    """Skill 74's model list (kie-model-registry.json), or None.

    KIE_LIVE_REGISTRY (Skill 74's own override) wins. Otherwise the same search
    validate_prompt._registry_path uses: this skill's parent tree, the skills dir
    env override, then the installed skills trees.
    """
    env = os.environ.get("KIE_LIVE_REGISTRY")
    if env:
        return Path(env) if Path(env).is_file() else None
    envd = os.environ.get("OPENCLAW_SKILLS_DIR")
    roots = list(Path(__file__).resolve().parents)
    if envd:
        roots.append(Path(envd))
    roots += [Path.home() / ".openclaw" / "skills", Path("/data/.openclaw/skills")]
    for root in roots:
        for name in ("74-kie-live-adapter", "kie-live-adapter"):
            candidate = root / name / "references" / "kie-model-registry.json"
            if candidate.is_file():
                return candidate
    return None

def _version_key(model):
    """Newest generation first: the numeric version as Skill 74's version_of reads it."""
    version = model.get("version")
    if not isinstance(version, list) or not all(isinstance(x, int) for x in version):
        return ()
    while version and version[-1] == 0:
        version = version[:-1]
    return tuple(version)

def default_model(capability="Text to Image"):
    """The default GPT Image model id for one capability: Skill 74's newest Sunburst generation."""
    pin = PINNED[capability]
    try:
        path = registry_path()
        if path is None:
            return pin
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        rows = doc.get("models") if isinstance(doc, dict) else None
        if not isinstance(rows, list):
            return pin
        candidates = [m for m in rows if isinstance(m, dict)
                      and m.get("family") == FAMILY and m.get("variant") == VARIANT
                      and capability in (m.get("taskType") or [])
                      and (m.get("schema") or {}).get("readable") is not False
                      and m.get("availability", "listed") == "listed"]
        if not candidates:
            return pin
        best = max(candidates, key=_version_key)
        model_id = best.get("id")
        return model_id if isinstance(model_id, str) and model_id.strip() else pin
    except Exception:  # an unreadable list is the pinned fallback, never a crash
        return pin

if __name__ == "__main__":
    import sys
    print(default_model(sys.argv[1] if len(sys.argv) > 1 else "Text to Image"))
