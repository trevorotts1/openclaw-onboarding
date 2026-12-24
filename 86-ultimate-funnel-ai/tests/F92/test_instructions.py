"""F92-A3 and A5: the instruction files gained only the named section and lines, phase one's F07 rows still
hold, no version stamp changed, and STUDIO.md lists every app command with its input, refusals and no-model
list."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures as fx  # noqa: E402

APP_COMMANDS = {
    "campaign.stop": ["run_id"],
    "page.block_map": ["page", "revision"],
    "page.move_section_up": ["page", "revision", "block_id"],
    "page.move_section_down": ["page", "revision", "block_id"],
    "page.copy_section": ["page", "revision", "block_id"],
    "page.hide_section": ["page", "revision", "block_id"],
    "page.show_section": ["page", "revision", "block_id"],
    "page.delete_section": ["page", "revision", "block_id"],
    "page.set_style": ["page", "revision", "block_id", "property", "value"],
    "page.swap_picture": ["page", "revision", "block_id", "media_ref"],
    "page.history": ["page"],
    "page.versions": ["page"],
    "page.undo_revision": ["page", "revision", "block_id"],
    "page.redo_revision": ["page", "revision", "block_id"],
    "page.restore_revision": ["page", "revision", "block_id", "target_revision"],
    "map.read": ["target", "target_kind", "target_id"],
    "tile.data": ["measure", "grouping", "period", "filters"],
    "tile.request": ["title", "measure", "grouping", "period", "filters"],
    "quiz.step_pages": ["page", "revision"],
    "quiz.change_text": ["page", "revision", "block_id", "offset", "old_words", "new_words"],
    "quiz.add_step": ["page", "revision", "block_id"],
    "quiz.remove_step": ["page", "revision", "block_id"],
    "quiz.move_step_up": ["page", "revision", "block_id"],
    "quiz.move_step_down": ["page", "revision", "block_id"],
    "design.import": ["link"],
    "design.link_state": [],
}
MODE_ROWS = [('"let me drive"', "drive_it_myself"), ('"manual mode"', "drive_it_myself"),
             ('"drive it myself"', "drive_it_myself"), ('"you do it"', "do_it_for_me"),
             ('"do it for me"', "do_it_for_me")]
PRECEDENCE = ["resolve an existing campaign before creating a new one", "seasonal sale exception survives",
              "stays with skill 83", "request for ads alone stays with skill 48", "focused single page stays with skill 71",
              "multi-step production stays with skill 49", "installation stays with skill 6",
              "workflow-only work stays with skill 44", "simple page-only request cannot start advertising",
              "never take a specialist's request", "respect declined departments"]
EXACT_SENTENCE = "The app is not turned on for you yet. I can do it here."
APP_SECTION = ("origin=<origin tag> | campaign=<run id or no campaign yet> | mode=<working mode> | "
               "Use Skill 86 for this campaign.")
CLOUD_PARAGRAPH = ("When Command Center reports that this company's app is on, hand every campaign command to the "
                   "cloud door and say the app's answer.")


def norm(text):
    return re.sub(r"\s+", " ", text).strip()


def parse_which_skill(text):
    start = text.index("<!-- WHICH-SKILL-TABLE:BEGIN -->") + len("<!-- WHICH-SKILL-TABLE:BEGIN -->")
    end = text.index("<!-- END WHICH-SKILL-TABLE -->")
    lines = [line.strip() for line in text[start:end].splitlines() if line.strip()]
    rows = []
    for line in lines[2:]:
        job, what, skill, folder, entry_point, features = [cell.strip() for cell in line.strip("|").split("|")]
        rows.append({"job": job, "what": what, "skill": int(skill), "folder": folder,
                     "entry_point": entry_point, "features": [f.strip() for f in features.split(",") if f.strip()]})
    return rows


class TestInstructions(unittest.TestCase):
    """F92-A3 and A5: only the named section and lines were added, and F07's instruction rows still hold."""

    def setUp(self):
        self.instr = (fx.ENGINE / "INSTRUCTIONS.md").read_text(encoding="utf-8")
        self.examples = (fx.ENGINE / "EXAMPLES.md").read_text(encoding="utf-8")
        self.skill = (fx.ENGINE / "SKILL.md").read_text(encoding="utf-8")
        self.instr_low = norm(self.instr).lower()
        self.skill_low = norm(self.skill).lower()

    def test_phase_one_f07_rows_still_pass(self):
        for phrase in PRECEDENCE:
            self.assertIn(phrase, self.skill_low, phrase)
            self.assertIn(phrase, self.instr_low, phrase)
        for phrase in ("check for a matching run by client, offer, destination and request id", "sop-07",
                       "may attach without rebuilding", "dedicated direct-response stack stays with skill 56",
                       "named dependency gap", "combined ad-to-result requests route under marketing"):
            self.assertIn(phrase, self.instr_low, phrase)
        self.assertIn(EXACT_SENTENCE, self.instr)
        for phrase, mode in MODE_ROWS:
            matching = [line for line in self.instr.splitlines() if phrase in line]
            self.assertEqual(1, len(matching), phrase)
            self.assertIn("campaign.set_mode", matching[0])
            self.assertIn(mode, matching[0])
            self.assertIn("campaign in hand", matching[0])
        self.assertIn("never start a new campaign", self.instr_low)
        self.assertIn("for the campaign in hand", self.instr_low)
        self.assertIn("a simple page-only request cannot start advertising", self.instr_low)
        expected = json.loads((fx.ENGINE / "ufa" / "core" / "contracts" / "which-skill.json").read_text(encoding="utf-8"))
        self.assertEqual(expected["rows"], parse_which_skill(self.instr))
        for state in ("working", "checking", "waiting_on_owner", "failed", "done", "cancelled"):
            self.assertIn(f"`{state}`", self.instr)
        work_order = self.instr.split("<!-- WORK-ORDER-TEXT:BEGIN -->", 1)[1].split("<!-- END WORK-ORDER-TEXT -->", 1)[0]
        for needle in ("Department:", "Campaign:", "Stage:", "Exact command:", "What finished means:",
                       "Register the result file as this card's deliverable."):
            self.assertIn(needle, work_order)
        self.assertNotIn("Task ID:", work_order)
        self.assertIn("posted once per stage, never once per step", self.instr_low)
        self.assertIn("say go and i will do the next step", self.instr_low)

    def test_the_new_section_teaches_the_header_line_origin_first_campaign_and_cloud_door(self):
        self.assertIn("header line", self.instr.lower())
        flat = norm(self.instr)
        self.assertIn(APP_SECTION, flat)
        self.assertIn("Read that line before anything else", flat)
        self.assertIn("pass the origin unchanged on every command", flat)
        self.assertIn("no campaign yet", flat)
        self.assertIn("start the campaign with phase one's own commands first", flat)
        self.assertIn("A section is written only when the owner asks for one", flat)
        self.assertIn(CLOUD_PARAGRAPH, flat)
        self.assertIn("header line", self.examples.lower())
        self.assertIn("no campaign yet", self.examples)
        self.assertIn("phase one's own commands first", self.examples)
        self.assertIn("origin=studio:chat_demo_1", self.examples)

    def test_nothing_outside_section_7_differs_from_the_text_without_f92(self):
        # The saved text is the build's own file at 2d3f6c620 with section 7 cut out; only the piece that owns another
        # section changes it, together with that section.
        start = self.instr.index("## 7. Messages from the app, and the cloud door\n")
        end = self.instr.index("\n## ", start) + 1
        saved = (fx.SAVED / "instructions_outside_section_7.txt").read_text(encoding="utf-8")
        self.maxDiff = None
        self.assertEqual(saved, self.instr[:start] + self.instr[end:])
        self.assertIn("`--origin <origin tag>` to the end of the command in section 8", norm(self.instr[start:end]))

    def test_no_version_stamp_was_edited(self):
        version_file = (fx.ENGINE / "skill-version.txt").read_text(encoding="utf-8")
        self.assertTrue(version_file.endswith("\n"))
        match = re.search(r"(?m)^version:\s*(\S+)\s*$", self.skill)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), version_file.strip())

    def test_studio_md_lists_every_app_command_input_refusals_and_no_model_list(self):
        text = (fx.ENGINE / "STUDIO.md").read_text(encoding="utf-8")
        rows = {}
        for line in text.splitlines():
            if line.startswith("| `") and line.rstrip().endswith("|"):
                cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
                if len(cells) == 5 and cells[0].strip("`") in APP_COMMANDS:
                    rows[cells[0].strip("`")] = cells
        self.assertEqual(set(APP_COMMANDS), set(rows), sorted(set(APP_COMMANDS) - set(rows)))
        for name, fields in APP_COMMANDS.items():
            _command, _piece, inputs, refusals, no_model = rows[name]
            for field in fields:
                self.assertIn(f"`{field}`", inputs, f"{name} input misses {field}")
            if not fields:
                self.assertIn("none", inputs.lower(), name)
            self.assertIn("refus", refusals.lower(), name)
            self.assertIn("no_model_commands()", no_model, name)
        self.assertIn("header line", text)
        self.assertIn("no campaign yet", text)
        self.assertIn("campaign.stop", text)
        self.assertIn("model call", text.lower())
        self.assertIn("nothing here reaches a live account", norm(text).lower())
        self.assertEqual(26, len(APP_COMMANDS))


if __name__ == "__main__":
    unittest.main()
