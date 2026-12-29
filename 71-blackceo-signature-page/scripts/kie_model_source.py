#!/usr/bin/env python3
"""Skill 71's default KIE image model ids come from Skill 74's one model list, not a local copy.

Skill 74 generates one model list from KIE's live catalog,
74-kie-live-adapter/references/kie-model-registry.json (`scripts/build_model_registry.py`).
The default GPT Image model is read from that list: the newest GPT Image generation
(07-kie-setup/references/kie-common-rules.md rule 13) in the Sunburst variant (AGENTS.md
N43; never flare) with a readable schema -- the same answer Skill 74
`latest-family --family gpt-image` gives. `KIE_LIVE_REGISTRY` overrides the list path,
the same env var Skill 74's own Adapter.registry() reads.

When the list cannot supply a model, refuse to guess.

Stdlib only. Never reads a key.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

FAMILY = "gpt-image"
VARIANT = "sunburst"  # AGENTS.md N43: the GPT Image default is Sunburst, never flare
class ModelSourceError(ValueError):
    pass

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
    path = registry_path()
    try:
        doc = json.loads(path.read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError):
        doc = None
    rows = doc.get("models") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        raise ModelSourceError("Cannot read Skill 74's model list. Install or update Skill 74.")
    candidates = [m for m in rows if isinstance(m, dict)
                  and m.get("family") == FAMILY and m.get("variant") == VARIANT
                  and isinstance(m.get("taskType"), list) and capability in m["taskType"]
                  and isinstance(m.get("schema"), dict) and m["schema"].get("readable") is True
                  and m.get("availability") == "listed"
                  and isinstance(m.get("id"), str) and m["id"].strip()]
    if not candidates:
        raise ModelSourceError(f"Skill 74's model list has no listed Sunburst model for {capability!r}.")
    return max(candidates, key=_version_key)["id"]

if __name__ == "__main__":
    import sys
    try:
        print(default_model(sys.argv[1] if len(sys.argv) > 1 else "Text to Image"))
    except ModelSourceError as exc:
        sys.exit(str(exc))
