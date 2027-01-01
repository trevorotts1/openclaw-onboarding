#!/usr/bin/env python3
"""set-podcast-models.py: record the client's writing model and judge model.

The podcast engine ships with no model chosen. This tool writes the client's
own models file beside the podcast job database, so the model router can
resolve both tiers and a skill update never erases the choice.

Usage:
  set-podcast-models.py --content <provider/model> --judge <provider/model>
  set-podcast-models.py --check

A model id is provider-qualified: openrouter/<vendor>/<model>,
ollama/<model>:cloud, or gemini/<model>.

Exit codes: 0 both tiers set and different, 2 usage error, 3 refused
(run as root, same model for both tiers, or unknown provider), 5 not set.
No secret is read, written or printed by this tool.
"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _router():
    sys.path.insert(0, str(HERE))
    import model_router
    return model_router


def _target_path():
    """The client's models file beside the job database (podcast_state.py
    resolve_db_path: PODCAST_DB_PATH, else $HOME/.openclaw/podcast-engine/
    podcast-engine.db). This mirrors the router's search so the file written
    here is the file the router reads first."""
    db_env = os.environ.get("PODCAST_DB_PATH", "").strip()
    if db_env:
        db = Path(db_env).expanduser()
    else:
        db = Path.home() / ".openclaw" / "podcast-engine" / "podcast-engine.db"
    return db.parent / "models.json"


def _check(mr):
    names = {}
    refused = False
    unset = False
    try:
        block, _path = mr.load_models_config(None)
    except Exception as exc:
        for tier in ("content", "qc_judge"):
            print("%s: REFUSED (%s)" % (tier, exc))
        return 3
    for tier in ("content", "qc_judge"):
        try:
            links = mr.resolve_selection(block, tier, None)
        except mr.ClientChoiceRequired:
            print("%s: NOT SET" % tier)
            unset = True
            continue
        except mr.ModelRouterError as exc:
            print("%s: REFUSED (%s)" % (tier, exc))
            refused = True
            continue
        names[tier] = "%s/%s" % (links[0].get("provider"), links[0].get("model"))
        print("%s: SET (%s)" % (tier, names[tier]))
    if refused:
        return 3
    if unset:
        return 5
    if names["content"] == names["qc_judge"]:
        print("REFUSED: the judge model must be different from the writing model.")
        return 3
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Record the client's podcast writing and judge models.")
    ap.add_argument("--content", help="writing model, provider-qualified")
    ap.add_argument("--judge", help="judge model, provider-qualified, different from the writing model")
    ap.add_argument("--check", action="store_true", help="report whether both tiers are set; write nothing")
    args = ap.parse_args(argv)
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("REFUSED: run as the node user, never root.", file=sys.stderr)
        return 3
    mr = _router()
    if args.check:
        return _check(mr)
    if not args.content or not args.judge:
        ap.print_usage(sys.stderr)
        print("both --content and --judge are required (or use --check)", file=sys.stderr)
        return 2
    target = _target_path()
    source = target if target.is_file() else Path(mr.MODELS_JSON_PATH)
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
        block = raw["podcast_engine"]
    except Exception as exc:
        print("REFUSED: cannot read %s (%s)" % (source, exc), file=sys.stderr)
        return 3
    try:
        links = [mr._link_from_choice(block, choice.strip(), tier)
                 for tier, choice in (("content", args.content),
                                      ("qc_judge", args.judge))]
    except mr.ModelRouterError as exc:
        print("REFUSED: %s" % exc, file=sys.stderr)
        return 3
    ids = ["%s/%s" % (l.get("provider"), l.get("model")) for l in links]
    if ids[0] == ids[1]:
        print("REFUSED: the judge model must be different from the writing model.", file=sys.stderr)
        return 3
    block["models"]["client_defaults"]["content"] = args.content.strip()
    block["models"]["client_defaults"]["qc_judge"] = args.judge.strip()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".models-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(raw, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, str(target))
    print("wrote %s" % target)
    return _check(mr)


if __name__ == "__main__":
    sys.exit(main())
