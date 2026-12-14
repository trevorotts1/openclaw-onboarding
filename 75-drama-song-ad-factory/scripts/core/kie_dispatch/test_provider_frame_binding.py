"""Actual governed admission joins approved still bytes to provider frames.

All upload callbacks are trapped offline. No provider output is claimed and
no reservation/transport may run in these tests.
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
from copy import deepcopy
import hashlib
import importlib
import os
import json
from pathlib import Path
import sys
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
from kie_dispatch import kie_dispatch as dispatch
from test_production_process import confirmed_run, complete_stage, approve_script, approve_storyboard
import production_process


class ProviderFrameBindingTest(unittest.TestCase):
    def setUp(self):
        # Retain pure cap checks while excluding their optional local adapter
        # audit, exactly as the existing production-process fixture does.
        for limits in {dispatch._PL, importlib.import_module('prompt_limits')}:
            audit = patch.object(limits, '_TRAIL_DONE', True)
            audit.start()
            self.addCleanup(audit.stop)
        authorized = os.environ.get('S75_TEST_TMP_ROOT')
        if authorized:
            assert Path(tempfile.gettempdir()).resolve().is_relative_to(Path(authorized).resolve()), tempfile.gettempdir()
        self.temp = tempfile.TemporaryDirectory(prefix='s75-frame-binding-')
        self.addCleanup(self.temp.cleanup)
        self.run = Path(self.temp.name) / 'run'
        self.prepare_run()

    def prepare_run(self, shot_overrides=None):
        confirmed_run(self.run, song=False)
        for stage in ('research', 'creative-strategy', 'script-lyrics'):
            complete_stage(self.run, stage)
        approve_script(self.run)
        for stage in ('music', 'continuity-bible', 'storyboard', 'image-keyframes'):
            complete_stage(self.run, stage)
        approve_storyboard(self.run, shot_overrides=shot_overrides)
        self.authority = production_process.admit_production(self.run, 'video-generation')
        self.assertTrue(self.authority['ok'], self.authority)
        gate = json.loads((self.run / 'storyboard/gate.json').read_text())
        prompt = 'The character takes a hopeful step in her own office. ' * 100
        self.request = {'model': 'minimax-h3/image-to-video', 'shot_id': 's1',
                        'input': {'prompt': prompt, 'duration': 4, 'resolution': '768P',
                                  'first_frame_url': 'https://example.invalid/never-approved-image.png',
                                  'last_frame_url': 'https://example.invalid/never-approved-ending.png'},
                        'storyboard': {'shots': gate['shots'][:1], 'review': gate['review']},
                        'card_receipt': {'answers': {'video_style': 'Lifelike 3D', 'audio_style': 'Soul Ballad',
                                                    'length': 120, 'video_model': 'MiniMax H3 768P'},
                                         'who': 'offline-owner-fixture', 'at': '2026-10-24'},
                        'prompt_receipt': {'prompt_sha256': hashlib.sha256(prompt.encode()).hexdigest(),
                                           'check': {'verdict': 'PASS', 'reasons': []}}}

    def submit_until_plan(self, request, estimated_cost=100):
        with patch.object(dispatch.L, 'plan', return_value={'outcome': 'parked', 'reason_code': 'OFFLINE_ZERO_SPEND_TRAP', 'next_action': ''}) as plan, patch.object(dispatch.L, 'reserve', side_effect=AssertionError('no reserve')) as reserve, patch.object(dispatch, '_call', side_effect=AssertionError('no transport')) as transport, \
                patch.object(subprocess, 'run', side_effect=AssertionError('external subprocess forbidden')) as processes, \
                patch.object(subprocess, 'Popen', side_effect=AssertionError('external process forbidden')) as popen, \
                patch.object(socket, 'socket', side_effect=AssertionError('network forbidden')) as sockets, \
                patch.object(socket, 'create_connection', side_effect=AssertionError('network forbidden')) as connections:
            result = dispatch.dispatch(model=request['model'], request=request,
                                       save_dir=self.run / 'video', ledger_db=self.run / 'spend.sqlite3',
                                       run_id=self.run.name, logical_key='probe/video', attempt_id='',
                                       estimated_cost=estimated_cost, prompt=request['input']['prompt'],
                                       stage='video-generation', state_store=self.run / 'control/state.sqlite3',
                                       video_job=True)
        self.assertEqual(reserve.call_count, 0)
        self.assertEqual(transport.call_count, 0)
        self.assertEqual(processes.call_count, 0, 'process/network blocker was invoked')
        self.assertEqual(popen.call_count, 0, 'process/network blocker was invoked')
        self.assertEqual(sockets.call_count, 0, 'process/network blocker was invoked')
        self.assertEqual(connections.call_count, 0, 'process/network blocker was invoked')
        return result, plan.call_count

    def uploaded(self, sid='s1', role='start'):
        seen = []
        def upload_transport(runner, adapter, args):
            self.assertEqual(args[0], 'upload')
            path = args[args.index('--file') + 1]
            seen.append(Path(path).read_bytes())
            return 0, {'data': {'download_url': 'https://kieai.redpandaai.co/uploaded-picture-' + sid + '-' + role + '.png'}}, ''
        # Exercise the actual default uploader path, trapping only the lower
        # transport. This is a zero-network protocol test, not a live upload.
        with patch.object(subprocess, 'run', side_effect=AssertionError('external subprocess forbidden')) as processes, \
                patch.object(subprocess, 'Popen', side_effect=AssertionError('external process forbidden')) as popen, \
                patch.object(socket, 'socket', side_effect=AssertionError('network forbidden')) as sockets, \
                patch.object(socket, 'create_connection', side_effect=AssertionError('network forbidden')) as connections:
            current_picture = importlib.import_module('lip_sync.lip_gate.picture_gate')
            actual_transport = current_picture._dispatch()
            with patch.object(actual_transport, '_call', side_effect=upload_transport):
                binding = dispatch.upload_storyboard_frame(self.run, sid, role=role)
            self.assertEqual(processes.call_count, 0, 'process/network blocker was invoked')
            self.assertEqual(popen.call_count, 0, 'process/network blocker was invoked')
            self.assertEqual(sockets.call_count, 0, 'process/network blocker was invoked')
            self.assertEqual(connections.call_count, 0, 'process/network blocker was invoked')
        self.assertEqual(len(seen), 1)
        sources = 'stills.json' if role == 'start' else 'end-stills.json'
        original = Path(json.loads((self.run / 'storyboard' / sources).read_text())[sid])
        self.assertEqual(seen[0], original.read_bytes())
        self.assertEqual(binding['sha256'], hashlib.sha256(seen[0]).hexdigest())
        return binding

    def test_unapproved_real_provider_frame_refuses_before_even_ledger_plan(self):
        result, calls = self.submit_until_plan(self.request)
        self.assertEqual(result['outcome'], 'rejected', result)
        self.assertEqual(result['reason_code'], 'PROVIDER_FRAME_UPLOAD_UNVERIFIED', result)
        self.assertEqual(calls, 0)

    def test_actual_approved_still_upload_admits_only_to_offline_plan_trap(self):
        start, end = self.uploaded(), self.uploaded(role='end')
        self.assertNotEqual(start['url'], end['url'])
        request = deepcopy(self.request)
        request['input'].update(first_frame_url=start['url'], last_frame_url=end['url'])
        request['frame_bindings'] = {'first_frame_url': start, 'last_frame_url': end}
        result, calls = self.submit_until_plan(request)
        self.assertEqual(result['reason_code'], 'OFFLINE_ZERO_SPEND_TRAP', result)
        request['input'].pop('last_frame_url')
        missing, missing_calls = self.submit_until_plan(request)
        self.assertEqual(missing['reason_code'], 'END_FRAME_URL_MISSING', missing)
        self.assertEqual(missing_calls, 0)
        self.assertEqual(calls, 1)
        self.assertFalse(result['evidence']['accepted_production'])

    def test_another_approved_shot_or_unbound_last_frame_cannot_substitute(self):
        other = self.uploaded('s2')
        request = deepcopy(self.request)
        request['input']['first_frame_url'] = other['url']
        request['frame_bindings'] = {'first_frame_url': other}
        result, calls = self.submit_until_plan(request)
        self.assertEqual(result['reason_code'], 'PROVIDER_FRAME_SHOT_MISMATCH', result)
        self.assertEqual(calls, 0)
        binding = self.uploaded()
        request['input']['first_frame_url'] = binding['url']
        request['input']['last_frame_url'] = 'https://example.invalid/unapproved-ending.png'
        request['frame_bindings'] = {'first_frame_url': binding, 'last_frame_url': binding}
        result, calls = self.submit_until_plan(request)
        self.assertIn(result['reason_code'],
                      ('PROVIDER_FRAME_APPROVAL_STALE', 'PROVIDER_FRAME_UPLOAD_UNVERIFIED'), result)
        self.assertEqual(calls, 0)

    # --- Trevor 2026-12-01: an approved START and an approved END picture ---

    def two_picture_run(self):
        """H3 now naturally runs through the same governed two-picture approval."""
        approved = self.authority['approved_storyboard']
        self.assertTrue(approved['end_stills_path'].endswith('end-stills.json'))
        return approved, self.request['storyboard']['shots']

    def frame_request(self, fields, bindings, run_id=None):
        return {'run_id': run_id or self.authority['run_id'], 'shot_id': 's1',
                'input': fields, 'frame_bindings': bindings}

    def test_bound_start_and_end_pictures_both_pass(self):
        approved, selected = self.two_picture_run()
        start, end = self.uploaded('s1', 'start'), self.uploaded('s1', 'end')
        self.assertEqual(start['frame_role'], 'start')
        self.assertEqual(end['frame_role'], 'end')
        request = self.frame_request({'first_frame_url': start['url'], 'last_frame_url': end['url']},
                                     {'first_frame_url': start, 'last_frame_url': end})
        self.assertIsNone(dispatch.provider_frame_refusal('bytedance/seedance-2-5', request, self.run, approved, selected))

    def test_a_start_receipt_cannot_stand_in_for_the_end_picture(self):
        approved, selected = self.two_picture_run()
        start, end = self.uploaded('s1', 'start'), self.uploaded('s1', 'end')
        request = self.frame_request({'first_frame_url': start['url'], 'last_frame_url': start['url']},
                                     {'first_frame_url': start, 'last_frame_url': start})
        refusal = dispatch.provider_frame_refusal('bytedance/seedance-2-5', request, self.run, approved, selected)
        self.assertIn(refusal['reason_code'], ('PROVIDER_FRAME_APPROVAL_STALE', 'PROVIDER_FRAME_UPLOAD_UNVERIFIED'), refusal)
        request = self.frame_request({'first_frame_url': start['url'], 'last_frame_url': end['url']},
                                     {'first_frame_url': start})
        refusal = dispatch.provider_frame_refusal('bytedance/seedance-2-5', request, self.run, approved, selected)
        self.assertEqual(refusal['reason_code'], 'PROVIDER_FRAME_UPLOAD_UNVERIFIED', refusal)

    def test_storyboard_approval_refuses_one_picture_under_two_names(self):
        """Z19 B2 at the approval: the same bytes cannot be start AND end.

        Two upload receipts of one approved still used to pass as a start +
        end pair because only per-field role was checked: the approved start
        and end files must be two DIFFERENT pictures before any dispatch.
        """
        import storyboard_director.approval_package as AP
        sb = (self.run.parent / "same-picture-approval") / 'storyboard'
        sb.mkdir(parents=True, exist_ok=True)
        still, end = sb / 's1.png', sb / 's1-end.png'
        still.write_bytes(b'the one approved picture')
        end.write_bytes(b'the one approved picture')
        shots = [{'shot_id': 's1', 'song_start': 0.0, 'song_end': 8.0,
                  'story_stage': 'frozen', 'location_id': 'office'}]
        contracts = {'s1': {'lyric_text': 'line 1', 'viewer_understanding': 'u',
                            'character_action': 'a', 'visible_emotion': 'hope'}}
        with self.assertRaises(AP.ApprovalError) as caught:
            AP.build(shots, contracts, {'s1': str(still)},
                     end_stills={'s1': str(end)})
        self.assertEqual(caught.exception.code, 'END_STILL_SAME_AS_START',
                         caught.exception)

    def test_an_end_picture_with_no_approved_end_entry_is_refused(self):
        approved = dict(self.authority['approved_storyboard'])
        approved.pop('end_stills_path')  # deliberately supply no approved end manifest
        selected = self.request['storyboard']['shots']
        binding = self.uploaded()
        request = self.frame_request({'first_frame_url': binding['url'], 'last_frame_url': 'https://fixture.invalid/end.png'},
                                     {'first_frame_url': binding})
        refusal = dispatch.provider_frame_refusal('bytedance/seedance-2-5', request, self.run, approved, selected)
        self.assertEqual(refusal['reason_code'], 'PROVIDER_END_FRAME_NOT_APPROVED', refusal)

    def test_tail_and_end_image_fields_are_checked_now(self):
        approved, selected = self.two_picture_run()
        start = self.uploaded('s1', 'start')
        for model, start_field, end_field in (('kling/v2-5-turbo-image-to-video-pro', 'image_url', 'tail_image_url'),
                                              ('hailuo/02-image-to-video-pro', 'image_url', 'end_image_url')):
            request = self.frame_request({start_field: start['url'], end_field: 'https://fixture.invalid/unapproved.png'},
                                         {start_field: start})
            refusal = dispatch.provider_frame_refusal(model, request, self.run, approved, selected)
            self.assertIsNotNone(refusal, model)
            self.assertEqual(refusal['reason_code'], 'PROVIDER_FRAME_UPLOAD_UNVERIFIED', refusal)

    def test_a_one_picture_model_refuses_an_end_picture_by_name(self):
        approved = self.authority['approved_storyboard']
        selected = self.request['storyboard']['shots']
        for model in ('happyhorse-1-1/image-to-video',):
            request = self.frame_request({'first_frame_url': 'https://fixture.invalid/a.png',
                                          'last_frame_url': 'https://fixture.invalid/b.png'}, {})
            refusal = dispatch.provider_frame_refusal(model, request, self.run, approved, selected)
            self.assertEqual(refusal['reason_code'], 'BOTH_FRAMES_IN_ONE_REQUEST', refusal)

    def test_stale_upload_metadata_or_plain_approved_label_is_not_authority(self):
        binding = self.uploaded()
        request = deepcopy(self.request)
        request['input']['first_frame_url'] = binding['url']
        request['frame_bindings'] = {'first_frame_url': binding}
        receipt = Path(binding['upload_receipt_path'])
        record = json.loads(receipt.read_text())
        record['storyboard_revision'] = 'stale-revision'
        receipt.write_text(json.dumps(record))
        result, calls = self.submit_until_plan(request)
        self.assertEqual(result['reason_code'], 'PROVIDER_FRAME_APPROVAL_STALE', result)
        self.assertEqual(calls, 0)
        request['frame_bindings'] = {'first_frame_url': {'approved': True, 'url': binding['url']}}
        result, calls = self.submit_until_plan(request)
        self.assertEqual(result['reason_code'], 'PROVIDER_FRAME_SHOT_MISMATCH', result)
        self.assertEqual(calls, 0)

    def test_custom_uploader_is_explicitly_offline_and_cannot_authorize_paid_frame(self):
        binding = dispatch.upload_storyboard_frame(self.run, 's1',
            uploader=lambda path: 'https://fixture.invalid/not-an-actual-upload.png')
        self.assertEqual(binding['execution_mode'], 'offline')
        self.assertFalse(binding['production_upload'])
        request = deepcopy(self.request)
        request['input']['first_frame_url'] = binding['url']
        request['frame_bindings'] = {'first_frame_url': binding}
        result, calls = self.submit_until_plan(request)
        self.assertEqual(result['reason_code'], 'PROVIDER_FRAME_UPLOAD_UNVERIFIED', result)
        self.assertEqual(calls, 0)

    def test_uploader_cannot_change_approved_source_or_uploaded_copy(self):
        def changing_uploader(path):
            Path(path).write_bytes(b'changed upload bytes')
            return 'https://fixture.invalid/changed.png'
        with self.assertRaises(dispatch.ProviderFrameBindingError) as caught:
            dispatch.upload_storyboard_frame(self.run, 's1', uploader=changing_uploader)
        self.assertEqual(caught.exception.code, 'PROVIDER_FRAME_CHANGED_DURING_UPLOAD')
        self.assertFalse((self.run / 'control/frame-uploads').exists())

    def test_reference_shots_require_a_pinned_list_before_approval(self):
        self.run = self.run.parent / "missing-reference-list"
        from storyboard_director.approval_package import ApprovalError
        with self.assertRaisesRegex(ApprovalError, "REFERENCE_IMAGE_URLS_REQUIRED"):
            self.prepare_run({"s1": {"model": "minimax-h3/reference-to-video",
                                      "route": "nine_picture"}})

    def test_reference_shots_approve_the_exact_list_and_use_its_actual_price(self):
        for count in (2, 9):
            self.run = self.run.parent / ("reference-run-%d" % count)
            refs = ["https://example.invalid/ref-%d.png" % i for i in range(count)]
            ref_model = "minimax-h3/reference-to-video"
            self.prepare_run({"s1": {"route": ref_model, "reference_image_urls": refs}})
            approved = self.authority["approved_storyboard"]
            shot_json = json.loads(Path(approved["shot_list_path"]).read_text())
            from storyboard_director import approval_runner
            self.assertNotIn("s1", approval_runner.current_end_stills(
                str(self.run), shot_json["shots"]))
            req = deepcopy(self.request)
            req["model"] = ref_model
            req["input"].pop("first_frame_url")
            req["input"].pop("last_frame_url")
            req["input"]["reference_image_urls"] = refs
            price = (8 * 4 + 4 * max(0, count - 5) + 1) // 2
            ready, calls = self.submit_until_plan(req, estimated_cost=price)
            self.assertEqual((ready["reason_code"], calls), ("OFFLINE_ZERO_SPEND_TRAP", 1), ready)
            cheap, calls = self.submit_until_plan(req, estimated_cost=price - 1)
            self.assertEqual((cheap["reason_code"], calls), ("H3_REFERENCE_PRICE_UNDERSTATED", 0), cheap)
            req["input"]["reference_image_urls"] = ["https://example.invalid/swapped.png", *refs[1:]]
            stale, calls = self.submit_until_plan(req)
            self.assertEqual((stale["reason_code"], calls), ("PROVIDER_REFERENCES_NOT_APPROVED", 0), stale)
            req["input"]["reference_image_urls"] = refs
            req["input"]["first_frame_url"] = "https://example.invalid/no-frame.png"
            mixed, calls = self.submit_until_plan(req)
            self.assertEqual((mixed["reason_code"], calls), ("REFERENCE_MIXED_WITH_FRAMES", 0), mixed)

    def test_text_to_video_and_existing_lipsync_path_have_no_new_frame_requirement(self):
        approved = self.authority['approved_storyboard']
        selected = self.request['storyboard']['shots']
        self.assertIsNone(dispatch.provider_frame_refusal('veo-3-1', {'input': {'prompt': 'text only'}}, self.run, approved, selected))
        self.assertIsNone(dispatch.provider_frame_refusal('kling/ai-avatar-standard', {'input': {'image_url': 'https://fixture.invalid/avatar'}}, self.run, approved, selected))
        request = deepcopy(self.request)
        request['input'].pop('first_frame_url')
        result, calls = self.submit_until_plan(request)
        self.assertEqual(result['reason_code'], 'PROVIDER_FRAME_REQUIRED', result)
        self.assertEqual(calls, 0)


class UploadURLValidationTest(unittest.TestCase):
    def test_url_validation_requires_https_and_a_real_host_without_network(self):
        for value in ('https://fixture.invalid/picture.png', 'https://cdn.example.invalid:443/image?sig=abc'):
            self.assertTrue(production_process.validate_upload_url(value), value)
        for value in (None, 42, '', 'https://', 'https:///image', 'http://fixture.invalid/image',
                      'https://host with spaces/image', 'https://user:password@host/image',
                      'https://host:bad/image', 'https://[bad/image'):
            self.assertFalse(production_process.validate_upload_url(value), repr(value))


if __name__ == '__main__':
    unittest.main()
