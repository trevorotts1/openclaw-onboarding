#!/usr/bin/env python3
"""
Drama / microdrama routing regression test (sections 67 and 68).

A client's drama or microdrama request must never route to a mini-movie / MMCS
system; it belongs to Skill 75 (75-drama-song-ad-factory, Drama Studio).

The words the client uses ("drama", "microdrama", "micro-drama", "drama series",
"Drama Studio") must be claimed by Skill 75 in its own description and trigger
text, in the workforce routing map, and in the video role SOPs (and Skill 47
must point a drama request to Skill 75). Skill 75 makes ONE drama-song ad per
run and builds no multi-episode series, so the routing text says so plainly.

This test is RED on onboarding main 63e792c9447a (the words are missing and the
routing map cannot match a microdrama request to Skill 75) and GREEN on the fix.

Run:  python3 tests/unit/drama-microdrama-routing.test.py
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SKILL75 = ROOT / "75-drama-song-ad-factory"
SKILL47 = ROOT / "47-movie-producer"
MAP = ROOT / "23-ai-workforce-blueprint" / "skill-department-map.json"
VIDEO_REAL = (ROOT / "23-ai-workforce-blueprint" / "department-groups" / "creative-media"
              / "23-ai-workforce-blueprint" / "templates" / "role-library" / "video")
CM = ROOT / "23-ai-workforce-blueprint" / "department-groups" / "creative-media"
NATIVE = (ROOT / "23-ai-workforce-blueprint" / "department-groups" / "leadership-planning"
          / "universal-sops" / "native-skill-invocation.md")
SOP00 = (ROOT / "23-ai-workforce-blueprint" / "department-groups" / "leadership-planning"
         / "23-ai-workforce-blueprint" / "master-orchestrator-dept" / "SOP-00-Owner-Task-Routing.md")

# The five client words the routing text must claim for Skill 75.
TERMS = ["drama", "microdrama", "micro-drama", "drama series", "drama studio"]

# The one routing sentence every video role / SOP carries (added outside the
# locked ### SOP sections; existing lines are untouched).
ROUTE_SENTENCE = (
    "Drama, microdrama, micro-drama, drama series and Drama Studio requests "
    "belong to Skill 75 (drama-song-ad-factory); never route them to a "
    "mini-movie skill or any other system."
)

VIDEO_ROLE_SOPS = [
    VIDEO_REAL / "vsl-video-sales-letter-specialist.md",
    VIDEO_REAL / "video-editor.md",
    VIDEO_REAL / "storyboard-pre-production-specialist.md",
    VIDEO_REAL / "qc-specialist-video.md",
    VIDEO_REAL / "automated-video-production-specialist-openmontage.md",
    VIDEO_REAL / "head-of-video-production.md",
    VIDEO_REAL / "sops" / "SOP--drama-song-ad-pipeline.md",
    VIDEO_REAL / "sops" / "SOP--automated-video-production-specialist-openmontage-sops.md",
    VIDEO_REAL / "sops" / "SOP--movie-producer-cross-role-handoff.md",
    VIDEO_REAL / "sops" / "SOP--movie-producer-documentary-montage-pipeline.md",
    VIDEO_REAL / "sops" / "SOP--movie-producer-rule-zero-budget.md",
    VIDEO_REAL / "sops" / "SOP--movie-producer-short-form-pipeline.md",
    VIDEO_REAL / "sops" / "SOP--movie-producer-vsl-pipeline.md",
    CM / "universal-sops" / "drama-song-ad-pipeline" / "README.md",
    CM / "universal-sops" / "video-pipeline-craft" / "README.md",
    CM / "universal-sops" / "video-production" / "README.md",
]

# The Department guide is generated (generate_how_to_use_docs.py) from the map.
DEPT_GUIDE = VIDEO_REAL / "how-to-use-this-department.md"

# Routing surfaces scanned for a mini-movie / MMCS route.
ROUTING_SURFACES = VIDEO_ROLE_SOPS + [
    DEPT_GUIDE,
    SKILL75 / "SKILL.md",
    SKILL75 / "INSTRUCTIONS.md",
    SKILL47 / "SKILL.md",
    SKILL47 / "INSTRUCTIONS.md",
    NATIVE,
    SOP00,
    MAP,
]


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def frontmatter(text: str) -> str:
    m = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    return m.group(1) if m else ""


def description_of(text: str) -> str:
    for line in frontmatter(text).splitlines():
        if line.startswith("description:"):
            return line.split(":", 1)[1].strip()
    return ""


def section(text: str, heading: str) -> str:
    start = text.find(heading)
    if start == -1:
        return ""
    nxt = re.search(r"^## ", text[start + len(heading):], re.MULTILINE)
    return text[start:start + len(heading) + (nxt.start() if nxt else len(text))]


def map_skills() -> dict:
    data = json.loads(read(MAP))
    return {s["skill"]: s for s in data["skills"]}


def has_all_terms(text: str) -> bool:
    low = " ".join(text.lower().split())
    return all(t in low for t in TERMS)


class DramaMicrodramaRouting(unittest.TestCase):

    # ---- Section 68: Skill 75 must claim the words -------------------------

    def test_skill75_frontmatter_description_claims_all_five_words(self):
        desc = description_of(read(SKILL75 / "SKILL.md"))
        self.assertTrue(has_all_terms(desc),
                        "Skill 75 SKILL.md description must name drama, microdrama, "
                        "micro-drama, drama series and Drama Studio")

    def test_skill75_description_says_one_ad_per_run_and_no_series_built(self):
        desc = description_of(read(SKILL75 / "SKILL.md")).lower()
        self.assertIn("one drama-song ad per run", desc)
        self.assertIn("series is not built", desc)
        self.assertIn("say so plainly", desc)
        self.assertIn("never hand the job to another system", desc)

    def test_skill75_route_boundaries_claims_the_words_and_truth(self):
        sec = section(read(SKILL75 / "SKILL.md"), "## Route boundaries").lower()
        self.assertTrue(has_all_terms(sec), "Route boundaries must carry all five words")
        self.assertIn("belong to this skill", sec)
        self.assertIn("one drama-song ad per run", sec)
        self.assertIn("series is not built", sec)
        self.assertIn("say so plainly", sec)
        self.assertIn("never hand the job to another system", sec)
        self.assertIn("mini-movie", sec)

    def test_skill75_instructions_route_boundaries_claims_the_words(self):
        instr = read(SKILL75 / "INSTRUCTIONS.md")
        self.assertIn(ROUTE_SENTENCE, instr)
        self.assertIn("one drama-song ad per run", instr.lower())
        self.assertIn("series is not built", instr.lower())

    # ---- Section 68: the workforce routing map -----------------------------

    def test_map_skill75_description_and_triggers_claim_all_five_words(self):
        s75 = map_skills()["75"]
        self.assertTrue(has_all_terms(s75["description"]),
                        "skill-department-map description for 75 must carry all five words")
        trig = " · ".join(s75.get("intent_triggers", []))
        self.assertTrue(has_all_terms(trig),
                        "skill-department-map intent_triggers for 75 must carry all five words")
        self.assertIn("one drama-song ad per run", s75["description"].lower())
        self.assertIn("say so plainly", s75["description"].lower())

    def test_no_other_skill_claims_microdrama_or_drama_series_or_drama_studio(self):
        strong = ["microdrama", "micro-drama", "drama series", "drama studio"]
        offenders = []
        for num, s in map_skills().items():
            if num == "75":
                continue
            blob = " ".join([s.get("slug", ""), s.get("description", ""),
                             " ".join(s.get("intent_triggers", []))]).lower()
            for t in strong:
                if t in blob:
                    offenders.append((num, t))
        self.assertEqual(offenders, [],
                         "only Skill 75 may claim microdrama / micro-drama / drama series / Drama Studio")

    def test_keyword_match_prefers_skill75_over_movie_producer(self):
        """CC's keyword fallback matches task words against name + description + triggers."""
        skills = map_skills()
        stop = {"make", "me", "my", "for", "the", "a", "an", "and", "with", "to", "of", "open"}
        blob = {num: " ".join([s.get("slug", ""), s.get("description", ""),
                               " ".join(s.get("intent_triggers", []))]).lower()
                for num, s in skills.items()}
        requests = [
            "make a microdrama series",
            "make a micro-drama",
            "make a drama series",
            "open Drama Studio and make a drama song ad",
        ]
        for req in requests:
            tokens = [w for w in re.findall(r"[a-z0-9_-]+", req.lower()) if w not in stop and len(w) >= 4]
            self.assertTrue(tokens)
            score = {num: sum(b.count(t) for t in tokens) for num, b in blob.items()}
            self.assertGreaterEqual(score["75"], 2, f"Skill 75 must match the request {req!r}")
            self.assertGreater(score["75"], score["47"],
                               f"Skill 75 must outscore Skill 47 movie-producer for {req!r}")
            top = max(score.values())
            self.assertEqual(score["75"], top,
                             f"a drama/microdrama request {req!r} must match Skill 75 first")

    # ---- Section 68: video role SOPs say the words belong to Skill 75 -----

    def test_every_video_role_sop_carries_the_routing_sentence(self):
        missing = []
        for path in VIDEO_ROLE_SOPS:
            if not path.is_file():
                missing.append(f"{path}: missing file")
                continue
            text = read(path)
            if ROUTE_SENTENCE not in text:
                missing.append(str(path.relative_to(ROOT)))
            elif not has_all_terms(ROUTE_SENTENCE):
                missing.append(f"{path}: sentence lacks a word")
        self.assertEqual(missing, [], "video roles and SOPs must carry the Skill 75 routing sentence")

    def test_video_department_guide_claims_the_words_from_the_map(self):
        text = read(DEPT_GUIDE)
        rows = [ln for ln in text.splitlines()
                if ln.lstrip().startswith("|") and "drama song ad" in ln.lower()]
        self.assertTrue(rows, "video department guide must list Skill 75 in its skills table")
        self.assertTrue(any(has_all_terms(r) for r in rows),
                        "video department guide Skill 75 row must carry all five words")

    # ---- Section 68: Skill 47 (movie-producer) points drama to Skill 75 ---

    def test_skill47_skill_and_instructions_point_drama_requests_to_skill75(self):
        for name in ("SKILL.md", "INSTRUCTIONS.md"):
            text = read(SKILL47 / name)
            self.assertIn(ROUTE_SENTENCE, text, f"47-movie-producer/{name} must point drama to Skill 75")

    def test_skill47_description_does_not_claim_microdrama(self):
        desc = description_of(read(SKILL47 / "SKILL.md")).lower()
        for t in ("microdrama", "micro-drama", "drama series", "drama studio", "mini-movie"):
            self.assertNotIn(t, desc)

    # ---- Section 68: the general rule, written once in the routing doctrine

    def test_native_skill_invocation_carries_the_uninstalled_skill_rule(self):
        text = read(NATIVE)
        self.assertIn("A skill that is not installed or cannot start is never picked", text)
        self.assertIn("which skill the job belongs to and why it cannot run", text)
        self.assertIn(ROUTE_SENTENCE, text)

    def test_sop00_owner_routing_has_drama_row_to_video(self):
        text = read(SOP00)
        rows = [ln for ln in text.splitlines()
                if ln.lstrip().startswith("|")
                and "drama, microdrama, micro-drama, drama series" in ln.lower()
                and "skill 75" in ln.lower()
                and "`video`" in ln]
        self.assertGreaterEqual(len(rows), 1, "SOP-00 needs a drama/microdrama routing row to video")

    # ---- Section 67: a drama / microdrama request can never route to MMCS -

    def test_no_routing_surface_names_mmcs_or_mini_movie_as_owner(self):
        problems = []
        for path in ROUTING_SURFACES:
            text = read(path)
            for i, line in enumerate(text.splitlines(), 1):
                low = line.lower()
                if "mmcs" in low or "mini-movie-creator" in low:
                    problems.append(f"{path.relative_to(ROOT)}:{i}: names MMCS / mini-movie-creator")
                if "mini-movie" in low and "never" not in low and "not " not in low:
                    problems.append(f"{path.relative_to(ROOT)}:{i}: mini-movie named without a never/not")
        self.assertEqual(problems, [])

    def test_no_map_trigger_or_skill_description_routes_drama_to_mini_movie(self):
        problems = []
        for num, s in map_skills().items():
            triggers = " ".join(s.get("intent_triggers", [])).lower()
            desc = (s.get("description", "") or "").lower()
            name = (s.get("slug", "") + " " + s.get("name", "")).lower()
            for t in ("mini-movie", "mini movie", "mini_movie", "mmcs", "mini-movie-creator"):
                if t in triggers or t in name:
                    problems.append(f"skill {num} trigger/name: {t}")
            if "mini-movie" in desc and "never" not in desc:
                problems.append(f"skill {num} description names a mini-movie without a never")
            for t in ("mini_movie", "mini movie", "mmcs", "mini-movie-creator"):
                if t in desc:
                    problems.append(f"skill {num} description: {t}")
        self.assertEqual(problems, [], "no skill in the routing map may be a mini-movie / MMCS route")

    def test_no_skill_frontmatter_claims_a_mini_movie_skill(self):
        problems = []
        for skill_md in sorted(ROOT.glob("[0-9][0-9]-*/SKILL.md")):
            fm = frontmatter(read(skill_md)).lower()
            for t in ("mini-movie-creator", "mini_movie", "mini movie", "mmcs"):
                if t in fm:
                    problems.append(f"{skill_md.relative_to(ROOT)}: {t}")
            if "mini-movie" in fm and "never" not in fm:
                problems.append(f"{skill_md.relative_to(ROOT)}: mini-movie without a never")
        self.assertEqual(problems, [], "no skill frontmatter may claim a mini-movie / MMCS skill")

    def test_no_repo_file_creates_a_mini_movie_creator_skill(self):
        needle = "mini-movie-" + "creator"  # built so this test never matches itself
        hits = []
        for p in ROOT.rglob("*"):
            if not p.is_file() or p.resolve() == Path(__file__).resolve():
                continue
            rel = p.relative_to(ROOT)
            if rel.parts[:1] in ((".git",), ("evidence",), ("working",)) or "tests/fixtures" in str(rel):
                continue
            if p.suffix.lower() not in (".py", ".sh", ".md", ".json", ".txt", ".yml", ".yaml", ".js", ".mjs", ".ts"):
                continue
            try:
                if needle in p.read_text(encoding="utf-8", errors="ignore"):
                    hits.append(str(rel))
            except OSError:
                continue
        self.assertEqual(hits, [], "no repo file may create or name the dead mini-movie-creator skill link")


if __name__ == "__main__":
    unittest.main(verbosity=2)
