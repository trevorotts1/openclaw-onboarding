"""Offline tests for complete managed inventory and hard subprocess deadline."""
import contextlib
import json
import io
import types
import urllib.request
import requests
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from crm.journal import InstallationBlocked, Journal
from crm import skill44, workflow_inventory as inv


class Inventory(unittest.TestCase):
    def setUp(self):
        # Shared synthetic grant + permission fixture, using the real installed SDK.
        import importlib.util
        path = Path(__file__).resolve().parents[2] / 'tests' / 'test_principal_binding.py'
        spec = importlib.util.spec_from_file_location('synthetic_principal_fixture', path)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        self.principal = module.PrincipalTests('test_inventory_child_uses_attested_real_sdk_and_scope')
        self.principal.setUp(); self.addCleanup(self.principal.doCleanups)
        self.binding = self.principal.binding
    def rows(self, n):
        return [{'id': 'ref' if i == 0 else 'id'+str(i), 'name': 'name'+str(i),
                 'locationId': 'loc', 'type': 'workflow', 'deleted': False} for i in range(n)]

    def test_two_stable_scans_fetch_pages_concurrently(self):
        rows = self.rows(401); barrier = threading.Barrier(4, timeout=3); counts = []; lock = threading.Lock()
        def fetch(path):
            q = parse_qs(urlsplit(path).query); off = int(q['offset'][0]); size = int(q['limit'][0])
            self.assertEqual(q['type'], ['workflow'])
            if off: barrier.wait()
            with lock: counts.append(off)
            return {'count': len(rows), 'offset': off, 'rows': rows[off:off+size]}
        output = inv.scan_stable(fetch, 'loc', 'co', 'ref')
        self.assertEqual(len(output), 401); self.assertEqual(len(counts), 10)
        self.assertEqual(counts.count(0), 2)

    def test_incomplete_bad_scope_and_unstable_rejected(self):
        good=self.rows(2)
        bad=[{'count': 2, 'rows':good[:1]}, {'rows':good}, {'count':True,'rows':good},
             {'count':2,'rows':[good[0],good[0]]}, {'count':2,'rows':[good[0],dict(good[1],locationId='foreign')]},
             {'count':2,'rows':[good[0],dict(good[1],companyId='foreign')]},
             {'count':2,'rows':[good[0],dict(good[1],type='directory')]},
             {'count':2,'rows':[good[0],dict(good[1],name='')]},
             {'count':1,'rows':[good[1]]}]
        for page in bad:
            with self.subTest(page=page), self.assertRaises(InstallationBlocked):
                inv.scan_stable(lambda _:page, 'loc','co','ref')
        calls=[]
        def changing(_):
            calls.append(1); rows=self.rows(2)
            if len(calls)>1: rows[1]['name']='changed'
            return {'count':2,'rows':rows}
        with self.assertRaises(InstallationBlocked):inv.scan_stable(changing,'loc','co','ref')

    def test_hard_deadline_kills_isolated_child(self):
        with tempfile.TemporaryDirectory() as folder:
            executable=Path(folder)/'sleeper';executable.write_text('#!/bin/sh\nexec /bin/sleep 10\n');executable.chmod(0o700)
            before=time.monotonic()
            with patch.object(inv.sys,'executable',str(executable)), self.assertRaises(InstallationBlocked):
                inv.bounded_inventory('location1','provider1','ref',self.binding,timeout=0.15)
            self.assertLess(time.monotonic()-before,3)

    def test_real_child_fails_closed_without_managed_credentials(self):
        with patch.dict(os.environ, {'GOHIGHLEVEL_LOCATION_ID': 'loc'}, clear=True):
            with self.assertRaises(InstallationBlocked):
                inv.bounded_inventory('location1', 'provider1', 'ref', self.binding, timeout=5)

    def test_malformed_child_output_cannot_authorize_absence(self):
        for payload in ('[]', 'not-json', json.dumps([{'id':'foreign','name':'x'}]),
                        json.dumps([{'id':'ref','name':'x'},{'id':'ref','name':'y'}])):
            with self.subTest(payload=payload), patch.object(inv.subprocess, 'run', return_value=SimpleNamespace(returncode=0,stdout=payload,stderr='')):
                with self.assertRaises(InstallationBlocked):inv.bounded_inventory('location1','provider1','ref',self.binding)

    def test_subprocess_environment_excludes_unrelated_secrets(self):
        done=SimpleNamespace(returncode=0,stdout=json.dumps([{'id':'ref','name':'synthetic'}]),stderr='')
        with patch.dict(os.environ,{'UNRELATED_SECRET':'must-not-pass'},clear=False), patch.object(inv.subprocess,'run',return_value=done) as run:
            self.assertEqual(inv.bounded_inventory('location1','provider1','ref',self.binding),[{'id':'ref','name':'synthetic'}])
            env=run.call_args.kwargs['env'];self.assertNotIn('UNRELATED_SECRET',env);self.assertEqual(env['GOHIGHLEVEL_LOCATION_ID'],'location1')
            self.assertEqual(run.call_args.kwargs['timeout'],45)

    def test_child_allows_only_synthetic_auth_and_scoped_list(self):
        # Actual SDK and synthetic auth; the shared fixture also checks the
        # child's request guard refuses unrelated methods and hosts.
        self.principal.test_inventory_child_uses_attested_real_sdk_and_scope()

    def test_driver_partial_inventory_stops_before_write(self):
        class J:
            state={'operations':{'workflow':{}}}
            would_write=False
            def apply(self,name,intent,write,observe,fields):
                if observe(None,None) is None:self.would_write=True
        draft={'name':'synthetic','folderId':'folder','templates':[{'id':'root','type':'x','attributes':{}}],
               'trigger':{},'allowMultiple':False}
        w=skill44.Workflow.__new__(skill44.Workflow);w.location='loc';w.company='co';w.reference='ref';w.principal_binding=self.binding
        called=[];w.client=SimpleNamespace(check_location=lambda:called.append('scope'))
        w.locks=SimpleNamespace(WriteLock=lambda _:contextlib.nullcontext());j=J()
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,{'CAF_DATA_DIR':folder}), \
             patch.object(skill44,'operator_input',return_value={'intent':{'draft':draft}}), \
             patch.object(inv,'bounded_inventory',side_effect=InstallationBlocked('timeout')):
            with self.assertRaises(InstallationBlocked):w.create({}, {},j)
        self.assertEqual(called,['scope']);self.assertFalse(j.would_write)

    def test_journal_timeout_after_known_id_does_not_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            state={'scope':{'synthetic':True},'operations':{}};j=Journal(Path(folder)/'j.json',state);writes=[]
            def write(_):writes.append(True);return 'synthetic'
            def observe(identifier,_):
                if identifier is None:return None
                raise InstallationBlocked('inventory timeout')
            with self.assertRaises(InstallationBlocked):j.apply('workflow',{'x':1},write,observe,())
            self.assertEqual(state['operations']['workflow']['id'],'synthetic')
            with self.assertRaises(InstallationBlocked):j.apply('workflow',{'x':1},write,lambda *_:None,())
            self.assertEqual(len(writes),1)


if __name__=='__main__':unittest.main()
