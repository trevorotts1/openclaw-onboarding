#!/usr/bin/env python3
"""world_bible.author_revision: re-author the episode World Bible from the run's
approved records, through ONE live dispatch on the run's BUILD binding
(``world_writer.dispatch_author`` + ``live_transport``), checked by the CHECK
binding, written only when both pass.

    python3 author_revision.py --run-dir RUN --attempt-id world-author-11 \
        --check-attempt-id world-check-11 --revision 2

The transport sends the approved records themselves (each verified against the
sha256 the request names), the world schema and WORLD_AUTHOR_INSTRUCTION.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

_CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _CORE not in sys.path:
    sys.path.insert(0, _CORE)

#: The approved records the world is authored from (and nothing else).
SOURCES = ("character/bible.json", "character/approval.json", "creative/blueprint.json",
           "creative/script.json", "creative/script-approval.json", "creative/story.json")

WORLD_AUTHOR_INSTRUCTION = """You author the episode World Bible for a short drama-song ad.
Use only the run's approved records as sources: the approved character bible and its approval, the blueprint, the approved script and the story, all given below. Never invent a person, a name, a place, a prop or an event they do not hold.
cast_refs must be exactly CAST_REFS. The approved character is named as the character bible names her: CAST_NAMES. Any other person is written as the records write them; the mother is "her mother", never a name.
Return one JSON object matching WORLD SCHEMA (do not include schema_version, kind, artifact_id, run_id, revision, provenance, seal, dependencies or content_digest). Every location is a place the approved script uses. Every scenes[].uses item is one of that location's layout.features; minutes_from_start runs forward and never exceeds era.span_minutes; every move between locations is listed in era.time_jumps. No real place, brand, prescription or document. JSON only."""

CHECK_INSTRUCTION = """You check an episode World Bible written by another model.
Use only the run's approved records below as sources. Confirm: cast_refs is exactly CAST_REFS; the only named person is CAST_NAMES; no other name appears anywhere (the mother is "her mother"); every location and scene action traces to the approved script, blueprint or story; nothing is invented.
Return JSON only: {"pass": true|false, "problems": ["..."]}."""


def _sha_file(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _records(run_dir, sources):
    """The source records, each verified against the sha256 the request names."""
    out = {}
    for rel, sha in sources.items():
        path = os.path.join(run_dir, rel)
        if _sha_file(path) != sha:
            raise ValueError("SOURCE_CHANGED: %s changed after the request was built" % rel)
        with open(path, encoding="utf-8") as fh:
            out[rel] = json.load(fh)
    return out


def _fill(text, cast_refs, names):
    return (text.replace("CAST_REFS", json.dumps(cast_refs))
                .replace("CAST_NAMES", ", ".join(names)))


def main(argv=None):
    from choice_card.intake_card import ai_models as AM
    from keyframes import still_writer as SW
    from keyframes import picture_lock as LK
    from world_bible import world_writer as WW
    ap = argparse.ArgumentParser(prog="author_revision")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--attempt-id", required=True)
    ap.add_argument("--check-attempt-id", required=True)
    ap.add_argument("--revision", type=int, required=True)
    ap.add_argument("--artifact-id", default=None)
    a = ap.parse_args(argv)
    run_dir = os.path.abspath(a.run_dir)

    bible, _ = LK._approved_characters(run_dir)          # refuses an unapproved bible
    cast_refs = [{"character_id": c["id"], "identity_revision": bible["revision"]}
                 for c in bible["characters"]]
    names = [str(c.get("name") or c["id"]) for c in bible["characters"]]
    old, old_rel, old_sha = LK.read_world(run_dir)
    schema_path = os.path.join(os.path.dirname(os.path.abspath(WW.__file__)), "world.schema.json")
    with open(schema_path, encoding="utf-8") as fh:
        schema = json.load(fh)
    inputs = {"sources": {rel: _sha_file(os.path.join(run_dir, rel)) for rel in SOURCES},
              "cast_refs": cast_refs,
              "supersedes": ({"path": old_rel, "revision": old.get("revision"),
                              "content_digest": old.get("content_digest"), "sha256": old_sha}
                             if old else None)}

    def fn(request):
        adm = AM.admit_dispatch(run_dir, AM.ROLE_BUILD)
        if not adm.get("ok"):
            raise ValueError("NOT_ADMITTED: %s" % adm.get("error_code"))
        recs = _records(run_dir, request["inputs"]["sources"])
        content = (_fill(WORLD_AUTHOR_INSTRUCTION, cast_refs, names)
                   + "\n\nWORLD SCHEMA:\n" + json.dumps(schema)
                   + "\n\nAPPROVED RECORDS:\n" + json.dumps(recs, ensure_ascii=False))
        resp = SW.openrouter_call({"messages": [{"role": "user", "content": content}],
                                   "response_format": {"type": "json_object"}}, adm)
        return {"raw": SW._json_of(resp["raw_text"]), "response_model": resp["response_model"],
                "resolved_provider_model": resp["resolved_provider_model"],
                "provider_job_id": resp.get("response_id")}

    disp = WW.dispatch_author(run_dir=run_dir, attempt_id=a.attempt_id, inputs=inputs,
                              runner=WW.live_transport(fn))
    rec = WW.author_world(disp["parsed_output"],
                          artifact_id=a.artifact_id or (old or {}).get("artifact_id")
                          or "world-episode", run_id=os.path.basename(run_dir),
                          revision=a.revision, dispatch=disp)
    if rec.get("cast_refs") != cast_refs:
        raise SystemExit("WORLD_CAST_NOT_APPROVED: cast_refs %r" % rec.get("cast_refs"))

    # CHECK binding: a different model reads the record against the same sources.
    adm = AM.admit_dispatch(run_dir, AM.ROLE_CHECK)
    if not adm.get("ok"):
        raise SystemExit("CHECK_NOT_ADMITTED: %s" % adm.get("error_code"))
    body = {k: v for k, v in rec.items() if k not in ("provenance", "seal")}
    content = (_fill(CHECK_INSTRUCTION, cast_refs, names) + "\n\nWORLD BIBLE:\n"
               + json.dumps(body, ensure_ascii=False) + "\n\nAPPROVED RECORDS:\n"
               + json.dumps(_records(run_dir, inputs["sources"]), ensure_ascii=False))
    req = {"messages": [{"role": "user", "content": content}],
           "response_format": {"type": "json_object"}}
    resp = SW.openrouter_call(req, adm)
    got = AM.record_attempt(run_dir, AM.ROLE_CHECK, a.check_attempt_id,
                            requested_model=adm["binding"]["model_id"],
                            resolved_provider_model=resp["resolved_provider_model"],
                            response_model=resp["response_model"], route=adm["binding"]["route"],
                            request_receipt=SW._sha(req), response_evidence="response_metadata")
    verdict = SW._json_of(resp["raw_text"])
    if not got.get("ok") or not verdict.get("pass"):
        json.dump({"outcome": "rejected", "check_recorded": got.get("ok"),
                   "verdict": verdict}, sys.stdout, indent=2)
        return 2
    out = os.path.join(run_dir, LK.WORLD_BIBLE_RELPATH)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=2, ensure_ascii=False)
    json.dump({"outcome": "ok", "path": out, "revision": rec.get("revision"),
               "cast_refs": rec.get("cast_refs"), "content_digest": rec.get("content_digest"),
               "check": verdict}, sys.stdout, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
