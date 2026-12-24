"""The look's reviewer may work in a folder of its own (an OpenClaw agent does), so its brief names the run folder."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "visual_repair.py"
spec = importlib.util.spec_from_file_location("visual_repair_brief", SCRIPT)
visual_repair = importlib.util.module_from_spec(spec)
spec.loader.exec_module(visual_repair)


class ReviewerBrief(unittest.TestCase):
    def test_the_brief_names_the_run_folder_the_packet_and_the_scripts_in_full(self):
        with tempfile.TemporaryDirectory() as folder:
            run_dir = Path(folder).resolve()
            packet = visual_repair.packet_folder(run_dir, "responsive-html")
            packet.mkdir(parents=True)
            _, brief = visual_repair.build_brief(run_dir, "responsive-html", 1, {"steps": ["Look."]}, "")
            for named in (run_dir, packet / "packet.json", SCRIPT.parent):
                self.assertIn(str(named), brief)


if __name__ == "__main__":
    unittest.main()
