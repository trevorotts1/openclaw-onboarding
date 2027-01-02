#!/usr/bin/env python3
"""Hermetic tests for the share kit: live-only, made once, every included guest."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SCRIPTS))

import share_kit  # noqa: E402


def _job_row(job_id="pj_1", **over):
    row = {
        "job_id": job_id, "status": "complete", "location_id": "loc-1",
        "contact_id": "host-contact", "episode_title": "T",
        "podbean_permalink": "https://listen.example/ep",
        "cover_image_url": "https://cdn.example/cover.jpg",
        "publish_timestamp": None, "submitter_first_name": "Pat",
        "submitter_last_name": "Doe",
    }
    row.update(over)
    return row


def _fixture_db(tmp_path, row, speakers):
    db = tmp_path / "jobs.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        "CREATE TABLE podcast_jobs (job_id TEXT, status TEXT, location_id TEXT, "
        "contact_id TEXT, episode_title TEXT, podbean_permalink TEXT, "
        "cover_image_url TEXT, publish_timestamp TEXT, submitter_first_name TEXT, "
        "submitter_last_name TEXT);"
        "CREATE TABLE podcast_speakers (speaker_id TEXT, job_id TEXT, "
        "contact_id TEXT, speaker_index INTEGER, role TEXT, included INTEGER);"
    )
    conn.execute(
        "INSERT INTO podcast_jobs VALUES (?,?,?,?,?,?,?,?,?,?)",
        (row["job_id"], row["status"], row["location_id"], row["contact_id"],
         row["episode_title"], row["podbean_permalink"], row["cover_image_url"],
         row["publish_timestamp"], row["submitter_first_name"],
         row["submitter_last_name"]))
    for index, (contact, role, included) in enumerate(speakers, 1):
        conn.execute(
            "INSERT INTO podcast_speakers VALUES (?,?,?,?,?,?)",
            ("spk-%d" % index, row["job_id"], contact, index, role, included))
    conn.commit()
    conn.close()
    return db


def test_share_kit_is_made_once_after_the_episode_is_live(tmp_path, capsys):
    row = _job_row()
    db = _fixture_db(tmp_path, row, [
        ("host-contact", "host", 1),
        ("guest-a", "guest", 1),
        ("guest-skip", "guest", 0),
    ])
    work = tmp_path / "work"
    work.mkdir()
    marker = {
        "status": "ok",
        "public_link": row["podbean_permalink"],
        "caption": "T\n\nListen: https://listen.example/ep",
        "square": {"path": str(work / "share-square.jpg"),
                   "url": "https://cdn.example/square.jpg"},
        "story": {"path": str(work / "share-story.jpg"),
                  "url": "https://cdn.example/story.jpg"},
        "contacts_done": ["guest-a", "host-contact"],
    }
    (work / "share-kit.json").write_text(json.dumps(marker), encoding="utf-8")
    rc = share_kit.main(["--job-id", "pj_1", "--db-path", str(db),
                         "--work-dir", str(work),
                         "--state-dir", str(tmp_path / "state"), "--json"])
    out = json.loads(capsys.readouterr().out)
    assert rc == share_kit.EXIT_OK
    assert out["disposition"] == "already_created"
    assert out["contacts"] == ["host-contact", "guest-a"]


def test_share_kit_writes_every_included_guest_contact(tmp_path, monkeypatch):
    row = _job_row()
    db = _fixture_db(tmp_path, row, [
        ("guest-a", "guest", 1),
        ("guest-skip", "guest", 0),
        ("guest-b", "guest", 1),
    ])
    loaded = share_kit._load_job(str(db), "pj_1")
    contacts = share_kit._target_contacts(str(db), loaded)
    assert contacts == ["host-contact", "guest-a", "guest-b"]
    written = []
    monkeypatch.setattr(
        share_kit, "_write_share_fields",
        lambda dataplane, contact_id, field_ids, values: written.append(contact_id))
    share_kit._write_contacts(object(), contacts, {}, {
        share_kit.SHARE_CAPTION_KEY: "T\n\nListen: https://listen.example/ep"})
    assert written == ["host-contact", "guest-a", "guest-b"]


def test_scheduled_episode_gets_no_share_kit_before_it_is_live():
    future = _job_row(publish_timestamp="2031-01-01T00:00:00Z")
    with pytest.raises(share_kit.ShareKitError) as excinfo:
        share_kit._require_finished(future)
    assert "scheduled release" in str(excinfo.value)
    assert "live" in str(excinfo.value)
    past = _job_row(publish_timestamp="2020-01-01T00:00:00Z")
    share_kit._require_finished(past)
