#!/usr/bin/env python3
"""Mutation checks for the strict promoted-draft alias proof; no repository writes."""
import copy
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
import sys
import csv
import gzip
import json
import shutil
import subprocess
sys.path.insert(0, str(Path(__file__).resolve().parent))
from wfc_alias_evidence import promoted_alias_is_proven


class PromotedAliasEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='wfc-alias-proof-')
        self.root = Path(self.temp.name).resolve()
        self.old = 'roles/_stage1_drafts/sales/role.md'
        self.target = 'groups/sales/roles/sales/role.md'
        self.archive = 'groups/sales/_archive/sales/role.md'
        self.final_before = 'old final bytes'
        self.final_after = 'new final bytes'
        for path, value in ((self.target, self.final_after), (self.archive, 'old draft bytes')):
            f = self.root/path; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(value)
        old = self.root/self.old; old.parent.mkdir(parents=True); old.symlink_to(os.path.relpath(self.root/self.target, old.parent))
        sha = lambda v: hashlib.sha256(v.encode()).hexdigest()
        self.row = {'path_before':self.old, 'path_after':self.archive, 'sha256':sha('old draft bytes')}
        self.finalrow = {'key':'onboarding:roles/sales/role.md','path_after':self.target,'sha256':sha(self.final_before)}
        self.entry = {'key':self.finalrow['key'], 'path':self.target, 'old_sha256':self.finalrow['sha256'],
                      'new_sha256':sha(self.final_after), 'ledger_row':'test', 'reason':'reviewed'}
        self.declared={self.old:self.target}; self.archived={self.old:self.archive}; self.baselines={self.target:[self.finalrow]}
    def tearDown(self):
        self.temp.cleanup()
    def check(self, entries=None):
        return promoted_alias_is_proven(str(self.root),self.row,self.declared,self.archived,self.baselines,
                                         [self.entry] if entries is None else entries)
    def test_exact_alias_archive_and_change_are_accepted(self):
        self.assertTrue(self.check())
    def test_changed_hash_key_path_or_missing_review_refused(self):
        for key,value in [('old_sha256','0'*64),('new_sha256','0'*64),('key','onboarding:other'),('path','groups/sales/other.md'),('ledger_row',''),('reason','')]:
            with self.subTest(key=key):
                altered=copy.copy(self.entry);altered[key]=value;self.assertFalse(self.check([altered]))
        self.assertFalse(self.check([]))
    def test_archive_loss_or_change_refused(self):
        (self.root/self.archive).write_text('changed old draft');self.assertFalse(self.check())
        (self.root/self.archive).unlink();self.assertFalse(self.check())
    def test_wrong_target_or_missing_map_refused(self):
        old=self.root/self.old;old.unlink();old.symlink_to(os.path.relpath(self.root/self.archive,old.parent));self.assertFalse(self.check())
        old.unlink();old.symlink_to(os.path.relpath(self.root/self.target,old.parent))
        self.declared[self.old]=self.archive;self.assertFalse(self.check())
        self.declared[self.old]=self.target;self.archived.clear();self.assertFalse(self.check())
    def test_duplicate_or_missing_baseline_target_refused(self):
        self.baselines[self.target]=[self.finalrow,self.finalrow];self.assertFalse(self.check())
        self.baselines.clear();self.assertFalse(self.check())
    def test_non_draft_path_refused(self):
        self.row['path_before']='roles/sales/role.md';self.assertFalse(self.check())


class OldPathGuardIntegrationTests(unittest.TestCase):
    def test_guard_rejects_changed_fragment_hash_or_target(self):
        # Exercise the real shell guard, including its baseline accounting, in
        # a disposable complete 2,664-row tree with 14 listed deletions (2,650
        # live rows), the shape of the live baseline. No real SOPs are touched.
        with tempfile.TemporaryDirectory(prefix='wfc-guard-proof-') as td:
            root=Path(td).resolve(); scripts=root/'scripts';scripts.mkdir()
            for name in ('test-old-paths-resolve.sh','wfc_alias_evidence.py'):
                shutil.copy2(Path(__file__).resolve().parent/name,scripts/name)
            base=root/'23-ai-workforce-blueprint/department-groups/_baseline';(base/'SOP-CHANGES.d').mkdir(parents=True)
            dg=base.parent; alias='roles/_stage1_drafts/sales/role.md';final_old='roles/sales/role.md'
            target='groups/sales/roles/sales/role.md';archive='groups/sales/_archive/sales/role.md'
            for rel,body in ((target,'new final'),(archive,'original draft')):
                f=root/rel;f.parent.mkdir(parents=True,exist_ok=True);f.write_text(body)
            for rel in (alias,final_old):
                f=root/rel;f.parent.mkdir(parents=True,exist_ok=True);f.symlink_to(os.path.relpath(root/target,f.parent))
            sha=lambda s:hashlib.sha256(s.encode()).hexdigest()
            rows=[{'key':'onboarding:'+alias,'path_before':alias,'path_after':archive,'sha256':sha('original draft')},
                  {'key':'onboarding:'+final_old,'path_before':final_old,'path_after':target,'sha256':sha('original final')}]
            aliases={alias:target,final_old:target}
            for i in range(2662):
                name='dummy/%04d'%i
                if i>=14:  # first fourteen dummy rows are the listed deletions: no file
                    f=root/name;f.parent.mkdir(exist_ok=True);f.write_text('base')
                rows.append({'key':'onboarding:'+name,'path_before':name,'path_after':name,'sha256':sha('base')});aliases[name]=name
            for i in range(10):
                dest=dg/('dept%02d'%i);dest.mkdir();(dest/'MOVE-MAP.json').write_text(json.dumps({'aliases':aliases if i==0 else {},'archived_as':{alias:archive} if i==0 else {}}))
            cols=['key','path_before','path_after','sha256']
            with gzip.open(base/'SOP-MAP.csv.gz','wt',newline='') as f:
                w=csv.DictWriter(f,fieldnames=cols);w.writeheader();w.writerows(rows)
            fields=['key','path','old_sha256','new_sha256','ledger_row','reason']
            with gzip.open(base/'SOP-CHANGES.csv.gz','wt',newline='') as f:csv.DictWriter(f,fieldnames=fields).writeheader()
            with (base/'SOP-CHANGES.d/deleted-fixture.csv').open('w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
                for i in range(14):
                    name='dummy/%04d'%i
                    w.writerow({'key':'onboarding:'+name,'path':name,'old_sha256':sha('base'),'new_sha256':'DELETED','ledger_row':'fixture','reason':'reviewed'})
            entry={'key':'onboarding:'+final_old,'path':target,'old_sha256':sha('original final'),'new_sha256':sha('new final'),'ledger_row':'fixture','reason':'reviewed'}
            fragment=base/'SOP-CHANGES.d/fixture.csv'
            def run(record):
                with fragment.open('w',newline='') as f:
                    writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerow(record)
                return subprocess.run(['bash',str(scripts/'test-old-paths-resolve.sh')],capture_output=True,text=True)
            valid=run(entry);self.assertEqual(valid.returncode,0,valid.stdout)
            for key,value in [('old_sha256','0'*64),('new_sha256','0'*64),('path','groups/other.md')]:
                with self.subTest(key=key):
                    altered=dict(entry);altered[key]=value;result=run(altered)
                    self.assertNotEqual(result.returncode,0)
                    self.assertIn('CHANGED '+alias,result.stdout)


if __name__=='__main__':
    unittest.main()
