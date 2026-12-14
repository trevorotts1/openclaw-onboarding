#!/usr/bin/env python3
"""Z28 D1 closure: doc persona predicates land gemini-embedding-001@3072 and
gemini-embedding-2@1536 each in exactly one named bucket. Run:
python3 tests/unit/embedding-persona-buckets-fixture.test.py"""
from __future__ import annotations
import sqlite3, unittest

ACTIVE_MODEL, ACTIVE_DIMS = "gemini-embedding-2", 3072

def buckets(conn):
    out = {}
    for slug, in conn.execute("SELECT slug FROM declared"):
        if not conn.execute("SELECT 1 FROM embeddings WHERE persona_id=?", (slug,)).fetchone():
            out.setdefault(slug, []).append("absent")
    for bucket, dim_ok in (
        ("wrong_model", "COALESCE(model,'') != :m"),
        ("wrong_dims", "model = :m AND dim IS NOT NULL AND dim != :d"),
        ("corrupt", "dim IS NOT NULL AND length(vector) != dim*4"),
    ):
        for slug, in conn.execute(
            f"SELECT persona_id FROM embeddings WHERE {dim_ok}",
            {"m": ACTIVE_MODEL, "d": ACTIVE_DIMS}):
            out.setdefault(slug, []).append(bucket)
    return out

class TestPersonaBuckets(unittest.TestCase):
    def test_two_dead_rows_each_land_once(self):
        c = sqlite3.connect(":memory:")
        c.executescript(
            "CREATE TABLE declared(slug TEXT);"
            "CREATE TABLE embeddings(persona_id TEXT, provider TEXT, model TEXT, dim INTEGER, vector BLOB);"
            "INSERT INTO declared VALUES ('retired'),('narrow'),('good'),('gone');"
            "INSERT INTO embeddings VALUES"
            " ('retired','gemini','gemini-embedding-001',3072,zeroblob(12288)),"
            " ('narrow','gemini','gemini-embedding-2',1536,zeroblob(6144)),"
            " ('good','gemini','gemini-embedding-2',3072,zeroblob(12288));")
        got = buckets(c)
        self.assertEqual(got["retired"], ["wrong_model"], got)
        self.assertEqual(got["narrow"], ["wrong_dims"], got)
        self.assertEqual(got["gone"], ["absent"], got)
        self.assertNotIn("good", got, got)

if __name__ == "__main__":
    unittest.main(verbosity=2)
