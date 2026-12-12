#!/usr/bin/env python3
# H6: podcast craft-cluster SOPs must file through department-groups
# (department/home_department/specialty/department_original), idempotent.
import sqlite3, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
SEEDER = ROOT / '32-command-center-setup/scripts/ingest-sop-library.py'

def main():
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / 'db.sqlite'
        usops = Path(td) / 'universal-sops/podcast-craft'
        usops.mkdir(parents=True)
        for i in range(1, 8):
            body = '# Podcast ' + str(i) + '\n\nDesc.\n\n## Step\n\nDo.\n'
            (usops / f'SOP-PODCAST-0{i}-TEST.md').write_text(body)
        conn = sqlite3.connect(db)
        conn.execute('CREATE TABLE sops (id TEXT PRIMARY KEY, slug TEXT, name TEXT, department TEXT, steps TEXT, persona_hints TEXT, template_vars_used TEXT, created_at TEXT, updated_at TEXT, home_department TEXT, specialty TEXT, department_original TEXT)')
        conn.commit()
        conn.close()
        for _ in range(2):
            r = subprocess.run([sys.executable, '-I', str(SEEDER), '--craft-clusters', '--db', str(db), '--universal-sops', str(Path(td) / 'universal-sops')], capture_output=True, text=True)
            assert r.returncode == 0, r.stdout + r.stderr
        conn = sqlite3.connect(db)
        rows = conn.execute('SELECT department, home_department, specialty, department_original FROM sops').fetchall()
        assert len(rows) == 7, rows
        assert all(r == ('creative-media', 'creative-media', 'podcast', 'podcast') for r in rows), rows
        print('PASS H6 podcast filing 7/7 creative-media, rerun no duplicates')

if __name__ == '__main__':
    main()
