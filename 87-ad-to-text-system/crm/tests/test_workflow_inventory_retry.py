"""Offline tests for retrying empty page reads and naming the failed condition."""
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from crm.journal import InstallationBlocked
from crm import workflow_inventory as inv


def rows(n):
    return [{'id': 'ref' if i == 0 else 'id' + str(i), 'name': 'name' + str(i),
             'locationId': 'loc', 'type': 'workflow', 'deleted': False} for i in range(n)]


def page(path, data):
    q = parse_qs(urlsplit(path).query)
    offset, limit = int(q['offset'][0]), int(q['limit'][0])
    return {'count': len(data), 'offset': offset, 'rows': data[offset:offset + limit]}


class RetryAndReason(unittest.TestCase):
    def test_error_answer_read_twice_then_scan_passes(self):
        data = rows(2)
        calls, sleeps = [], []
        def fetch(path):
            calls.append(path)
            if len(calls) == 1:
                return {'_error': True, 'http_code': 503}
            return page(path, data)
        with patch.object(inv.time, 'sleep', side_effect=sleeps.append):
            output = inv.scan_stable(fetch, 'loc', 'co', 'ref')
        self.assertEqual(output, [{'id': 'ref', 'name': 'name0'}, {'id': 'id1', 'name': 'name1'}])
        # The failed read took exactly two fetches; the second scan read the page once.
        self.assertEqual(calls, [calls[0]] * 3)
        self.assertEqual(sleeps, [1])

    def test_single_read_calls_fetch_exactly_twice(self):
        calls, sleeps = [], []
        def fetch(path):
            calls.append(path)
            return {'_error': True, 'http_code': 500} if len(calls) == 1 else {'ok': True}
        with patch.object(inv.time, 'sleep', side_effect=sleeps.append):
            self.assertEqual(inv._read_page(fetch, '/p'), {'ok': True})
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [1])

    def test_wrong_count_refuses_at_once_with_count_changed(self):
        data = rows(4)
        calls, sleeps = [], []
        def fetch(path):
            offset = int(parse_qs(urlsplit(path).query)['offset'][0])
            calls.append(offset)
            if offset:
                return {'count': 3, 'offset': offset, 'rows': data[offset:offset + 2]}
            return page(path, data)
        with patch.object(inv.time, 'sleep', side_effect=sleeps.append):
            with self.assertRaises(InstallationBlocked) as caught:
                inv.scan_stable(fetch, 'loc', 'co', 'ref', page_size=2)
        self.assertEqual(caught.exception.reason, 'count-changed')
        self.assertIn('Managed workflow inventory is incomplete or changed: count-changed', str(caught.exception))
        self.assertEqual(calls, [0, 2])
        self.assertEqual(sleeps, [])

    def test_retry_classifies_errors_and_pauses_429_twice(self):
        for answer, word, pauses in ((None, 'page-auth', [1, 2]),
                                     ({'_error': True, 'http_code': 429}, 'page-error-429', [2, 2]),
                                     ({'_error': True, 'http_code': 503}, 'page-error-5xx', [1, 2]),
                                     ({'_error': True, 'http_code': None}, 'page-no-answer', [1, 2]),
                                     ({'_error': True, 'http_code': 404}, 'page-no-answer', [1, 2])):
            calls, sleeps = [], []
            def fetch(path):
                calls.append(path)
                return answer
            with self.subTest(answer=answer), patch.object(inv.time, 'sleep', side_effect=sleeps.append):
                with self.assertRaises(InstallationBlocked) as caught:
                    inv.scan_stable(fetch, 'loc', 'co', 'ref')
            self.assertEqual(caught.exception.reason, word)
            self.assertEqual(len(calls), 3)
            self.assertEqual(sleeps, pauses)

    def test_parent_appends_known_reason_and_ignores_unknown(self):
        binding = {'observed': {'providerCompanyId': 'co'}, 'scope': {'locationId': 'loc'}}
        for reason, message in (('page-no-answer', 'Managed workflow inventory is incomplete or changed: page-no-answer'),
                                ('raw provider text', 'Managed workflow inventory is incomplete or changed')):
            done = SimpleNamespace(returncode=1, stdout=reason, stderr='')
            with self.subTest(reason=reason), \
                 patch('crm.principal_binding.check_environment', return_value=None), \
                 patch.object(inv.subprocess, 'run', return_value=done):
                with self.assertRaises(InstallationBlocked) as caught:
                    inv.bounded_inventory('loc', 'co', 'ref', binding)
            self.assertEqual(str(caught.exception), message)

    def test_child_prints_only_reason_and_exits_nonzero(self):
        root = Path(__file__).resolve().parents[2]
        done = subprocess.run([sys.executable, '-B', '-m', 'crm.workflow_inventory', '--child'],
                              input='not-json', cwd=str(root), text=True, capture_output=True, timeout=30, check=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, 'settings')


if __name__ == '__main__':
    unittest.main()
