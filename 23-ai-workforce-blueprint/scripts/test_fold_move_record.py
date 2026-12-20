#!/usr/bin/env python3
"""The department fold writes a move record (old path -> new path, sha256) that ready-check reads.
Run: python3 -I test_fold_move_record.py
"""
import hashlib, importlib.util, json, sys, tempfile, types, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
_s = importlib.util.spec_from_file_location("ccc", HERE / "core-company-convert.py")
ccc = importlib.util.module_from_spec(_s); sys.modules["ccc"] = ccc; _s.loader.exec_module(ccc)

class FoldMoveRecord(unittest.TestCase):
    def test_record_names_every_real_file_with_its_sha(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); src = d / "agents" / "dept-x"; (src / "memory").mkdir(parents=True)
            (src / "memory" / "m.md").write_text("body\n"); (src / "link.md").symlink_to(src / "memory" / "m.md")
            dest = d / "agents-retired" / "dept-x"
            rows = ccc._fold_move_rows(src, dest)
            self.assertEqual(rows, [{"old_path": str(src / "memory" / "m.md"), "new_path": str(dest / "memory" / "m.md"),
                                     "sha256": hashlib.sha256(b"body\n").hexdigest()}])
            box = types.SimpleNamespace(root=d)
            ccc._record_fold_moves(box, rows); ccc._record_fold_moves(box, rows)  # second run adds nothing
            got = json.loads((d / "state" / "department-fold-moves.json").read_text())
            self.assertEqual(got["moves"], rows)

if __name__ == "__main__":
    unittest.main()
