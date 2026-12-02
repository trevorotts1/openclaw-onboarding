"""world_bible.author_revision: one live dispatch on the BUILD binding, checked by
the CHECK binding, written only on a pass. No network: the OpenRouter seam is a
deterministic fake answering with the bound model's identity.

Run: python3 -m pytest -q scripts/core/world_bible/test_author_revision.py
"""
import copy
import json
import os
import sys
import tempfile
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE / "world_bible"))
sys.path.insert(0, str(CORE))  # CORE stays first: the package, not world_bible.py

import test_world_writer_s75_t08 as TW  # noqa: E402
from choice_card.intake_card import ai_models as AM  # noqa: E402
from keyframes import still_writer as SW  # noqa: E402
from world_bible import author_revision as AR  # noqa: E402

BIBLE = {"schema": "test", "revision": 1, "characters": [{"id": "ada", "name": "Ada"}]}


def _run(tmp):
    run = Path(tmp) / "run"
    for d in ("character", "creative", "world"):
        (run / d).mkdir(parents=True)
    (run / "character" / "bible.json").write_text(json.dumps(BIBLE))
    (run / "character" / "approval.json").write_text(
        json.dumps({"status": "approved", "bible_revision": 1}))
    for rel in ("blueprint", "script", "script-approval", "story"):
        (run / "creative" / ("%s.json" % rel)).write_text(json.dumps({"id": rel}))
    assert AM.bind_roles(str(run), TW.BUILD_MODEL, TW.CHECK_MODEL, runtime="openclaw")["ok"]
    return run


def _fake(verdict, sent):
    body = TW.fixture_body()
    body["cast_refs"] = [{"character_id": "ada", "identity_revision": 1}]

    def call(request, admission):
        sent.append((admission["role"], request["messages"][0]["content"]))
        model = admission["binding"]["request_id"]
        raw = body if admission["role"] == "build" else verdict
        return {"raw_text": json.dumps(raw), "response_model": model,
                "resolved_provider_model": model, "response_id": "gen-1"}
    return call


def test_revision_is_written_only_after_the_check_passes(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        run = _run(tmp)
        sent = []
        monkeypatch.setattr(SW, "openrouter_call", _fake({"pass": True, "problems": []}, sent))
        assert AR.main(["--run-dir", str(run), "--attempt-id", "world-author-11",
                        "--check-attempt-id", "world-check-11", "--revision", "2"]) == 0
        rec = json.loads((run / "world" / "bible.json").read_text())
        assert rec["revision"] == 2
        assert rec["cast_refs"] == [{"character_id": "ada", "identity_revision": 1}]
        assert [r for r, _ in sent] == ["build", "check"]
        assert all("Use only the run's approved records" in c for _, c in sent)
        roles = [a["role"] for a in AM.load_bindings(str(run))["attempts"]]
        assert roles == ["build", "check"]


def test_a_failed_check_writes_nothing(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        run = _run(tmp)
        monkeypatch.setattr(SW, "openrouter_call",
                            _fake({"pass": False, "problems": ["names Nia"]}, []))
        assert AR.main(["--run-dir", str(run), "--attempt-id", "world-author-11",
                        "--check-attempt-id", "world-check-11", "--revision", "2"]) == 2
        assert not (run / "world" / "bible.json").exists()


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
