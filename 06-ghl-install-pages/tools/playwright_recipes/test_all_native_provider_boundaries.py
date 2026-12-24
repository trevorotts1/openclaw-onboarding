"""Every current concrete editor action requires its maintained native proof path.

The callbacks are deliberately plausible generic provider receipts: operation,
location, a completion status, and a root ID for creation. None contains the
compiled step receipts. A broad capability cannot authorize those native jobs.
"""
import ast
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import editor_replay
import host
import recipe_cli
import skill6_playwright as runner
import split_finish
from receipt_validation import CREATE_ROOTS
from test_native_provider_boundaries import form_cases, other_cases, probes

def native_cases(root):
 asset=root/'approved.png';asset.write_bytes(b'\x89PNG\r\n\x1a\nAPPROVED')
 for k,o,d,*_ in form_cases():yield k,o,d
 yield from other_cases(asset)
 for k in ('short','choice','radio','yes_no','quiz_dropdown','quiz_multi','written'):
  from test_fourth_control_integration import request
  o,d,_=request(k);yield 'quiz_'+k,o,d
 from test_quiz_creation import inputs as marketing_quiz
 yield 'marketing_quiz_creation','quizzes.create',marketing_quiz()
 from test_split_variant_native import inputs as split_variant
 yield 'native_split_variant','funnels.split_variant',split_variant()
 from test_split_finish import inputs as split_finish_inputs
 yield 'native_split_finish','funnels.split_finish',split_finish_inputs()
 from test_split_stats import inputs as split_stats_inputs
 yield 'native_split_stats','funnels.split_stats',split_stats_inputs()
 from test_survey_multiline_configuration import configuration as survey_multiline_properties
 yield 'survey_multiline_properties','surveys.configure',survey_multiline_properties()
 from test_address_parent import inputs as address_parent
 yield 'address_parent','forms.configure',address_parent()
 from test_survey_text_populated import configuration as survey_text_properties
 yield 'survey_text_properties','surveys.configure',survey_text_properties()
 from test_survey_widget_families import inputs as survey_number_properties
 yield 'survey_number_properties','surveys.configure',survey_number_properties()
 from test_survey_creation import inputs as whole_survey
 yield 'whole_survey_creation','surveys.create',whole_survey()
 from test_survey_number_creation import inputs as number_survey
 yield 'number_survey_creation','surveys.create',number_survey()
 from test_survey_checkbox_creation import inputs as checkbox_survey, configuration as checkbox_properties
 yield 'checkbox_survey_creation','surveys.create',checkbox_survey()
 yield 'checkbox_survey_properties','surveys.configure',checkbox_properties()
 from test_survey_condition_outcomes import step as survey_outcomes
 outcome=survey_outcomes()['payload'];common={key:outcome.pop(key) for key in ('location_id','location_name','start_url')}
 yield 'survey_condition_outcomes','surveys.configure',{**common,'configuration':outcome}
 from test_survey_submission import inputs as survey_submission
 for mode in ('Message','Redirect to URL'):
  yield 'survey_submission_'+mode,'surveys.configure',survey_submission(mode)
 from test_survey_dropdown_creation import inputs as dropdown_survey, configuration as dropdown_properties
 for family in ('single_dropdown','multi_dropdown'):
  yield family+'_survey_creation','surveys.create',dropdown_survey(family)
  yield family+'_survey_properties','surveys.configure',dropdown_properties(family)
 from test_survey_radio_creation import inputs as survey_radio
 yield 'survey_radio_creation','surveys.create',survey_radio()
 from test_quiz_picture_questions import request as picture_choice
 yield 'quiz_picture_choice','quizzes.configure',picture_choice()
 from test_field_placement_integration import inputs
 base=inputs();base.pop('add_fields')
 yield 'saved_section_inventory','pages.saved_section',{**base,'saved_section':{'operation':'inventory','profile':'saved-assets-new','expected_saved_inventory':[]}}
 for k,extra in [('builtin',{'add_fields':['Website']}),('field_properties',{'fields':[{'field':'Last Name','required':True}]}),('address',{'address_fields':[{'field':'Street Address','current_query_key':'address','query_key':'street_address'}]}),('consent',{'consent':{'expected_query_key':'terms_and_conditions','required':True,'expected_required':False}})]:yield k,'forms.configure',{**base,**extra}
 from test_form_widget_families import inputs as form_widgets
 for family in ('number','checkbox','file_upload','signature','single_dropdown','multi_dropdown','url'):
  yield 'form_widget_'+family,'forms.configure',form_widgets(family)
 yield 'settings','forms.settings',{**base,'settings':{'save_progress':True}}
 from test_form_schedule import spec
 yield 'schedule','forms.settings',{**base,'schedule':spec()['schedule']}
 from test_form_order_confirmation import plan
 p=plan()['payload'];yield 'paymentoutcome','forms.submission',{**{k:p[k] for k in ('location_id','location_name','start_url')},'submission':{'mode':'Order Confirmation',**{k:v for k,v in p.items() if k not in ('location_id','location_name','start_url')}}}
 yield 'cssradius','forms.style',{**base,'radius':12}
 yield 'singlecondition','forms.conditions',{**base,'condition':{'if_field':'Last Name','operator':'Is Filled','target':'First Name'}}
 from test_form_condition_groups import plan as group
 yield 'compoundcondition','forms.conditions',{**base,'condition':{k:v for k,v in group().items() if k!='action'}}
 from test_meeting_first_cohosts import inputs as first_cohosts
 first=first_cohosts();common={key:first.pop(key) for key in ('location_id','location_name','start_url')}
 yield 'first_meeting_cohosts','meetings.setup',{**common,'meeting':first}
 from test_next_control_integration import NativeDynamicIntegrationTests
 yield 'dynamic_calendar','meetings.integrate',NativeDynamicIntegrationTests().data()
 from test_native_course_live_session import valid as course_live_session
 yield 'course_live_session','meetings.integrate',{**course_live_session(),'integration_mode':'course_live_session'}
 from test_meeting_oauth_handoff import inputs as provider_oauth_handoff
 yield 'provider_oauth_handoff','meetings.integrate',provider_oauth_handoff()
 from test_community_event_host import inputs as event
 yield 'community_event','meetings.integrate',event()
 from test_quiz_ui import configuration
 yield 'quiz_existing','quizzes.configure',{**base,'start_url':base['start_url'].replace('form-builder-v2','quiz-builder-v2'),'configuration':configuration()}
 for op in ('forms.create','surveys.create','quizzes.create'):
  yield op,op,{**base,'name':'Approved fixture',**({'fixture':True} if op=='quizzes.create' else {})}
 from test_community_creation_identity import step
 c=step();ctx=c.pop('_context');c.pop('action');yield 'community_create','communities.create',{**ctx,'community':c}
 from test_community_portal import inputs as portal
 from test_community_details import details_inputs
 from test_community_courses import inputs as courses
 from test_community_branding import inputs as branding
 for k,fn in [('channels',portal),('details',details_inputs),('community_courses',courses)]:yield k,'communities.configure',fn()
 yield 'branding','communities.configure',branding(asset)
 access=json.loads((Path(__file__).parent/'examples/community-access.json').read_text());yield 'access','communities.configure',access
 from test_course_block_media import inputs as block
 yield 'course_block_image','courses.configure_ui',block(asset)
 from test_course_custom_image_removal import inputs as custom_image_removal
 yield 'course_custom_image_removal','courses.configure_ui',custom_image_removal()
 from test_course_video_blocks import base as video_base
 video_asset=root/'approved.mp4';video_asset.write_bytes(b'\x00\x00\x00\x18ftypmp42APPROVED_VIDEO')
 yield 'course_video_blocks','courses.configure_ui',{**video_base(),'video_blocks':{
  'expected_inventory':[{'id':'categoryBlock','type':'Category Block'}],
  'append':[{'video':{'file':str(video_asset),'sha256':hashlib.sha256(video_asset.read_bytes()).hexdigest()}}]}}
 from test_course_text_blocks import inputs as text
 yield 'course_text_blocks','courses.configure_ui',text()
 from test_course_section_media import inputs as section_images
 yield 'course_section_media','courses.configure_ui',section_images(str(asset),hashlib.sha256(asset.read_bytes()).hexdigest())
 from test_course_image_blocks import inputs as image_blocks
 yield 'course_image_blocks','courses.configure_ui',image_blocks()
 from test_contact_field_dependencies import large
 yield 'contact_field_chain','forms.configure',{
  'location_id':'LOC','location_name':'Fixture Account',
  'start_url':'https://app.convertandflow.com/v2/location/LOC/form-builder-v2/FORM',
  'contact_field_plan':{'expected_form_name':'Existing form','fields':[large()],
   'native_bindings':[{'field_key':'contact.audience','native_query_key':'audience:_who?',
    'expected_label':'Audience','expected_placeholder':'Describe your audience. '}]}}
 profile={'capture_source':'fixture exact UI controls','steps':[{'action':'expect_text','target':{'by':'role','role':'heading','value':'Approved fixture'},'value':'Approved fixture'}]}
 for op in ('forms.configure','courses.configure_ui','communities.configure','funnels.split_variant','meetings.integrate'):
  yield op+'_options',op,{**base,'options':profile}
 html=root/'page.html';html.write_text('<p>Approved fixture</p>')
 seo={'title':'Approved fixture','description':'Approved fixture description','author':'Fixture','canonical':'https://example.com/fixture','canonical_host':'example.com','keywords':['approved fixture','fixture','approved'],'page_copy':'approved fixture','author_source':'fixture','keyword_source':'fixture'}
 for op in ('funnels.create','funnels.add_page','websites.create','websites.add_page'):
  yield op,op,{**base,'container_name':'Approved fixture','page_name':'Approved fixture','path':'/fixture'}
 yield 'layout','pages.layout',{**base,'layout':{'section_id':'section_fixture','columns':2}}
 yield 'responsive','pages.responsive',{**base,'responsive':{'profile':'funnel_row_width_v1','section_id':'section_fixture','row_id':'row_fixture','device':'desktop','width_percent':80}}
 yield 'seo','pages.seo',{**base,'seo':seo}
 yield 'code','pages.install_code',{**base,'file':str(html),'marker':'Approved fixture','seo':seo}
 embed=root/'embed.html';embed.write_text('<iframe id="demo-frame" src="https://example.com/app"></iframe>')
 yield 'embedpage','pages.install_embed',{**base,'file':str(embed),'marker':'example.com/app','seo':seo,'embed_receipt':{'status':'PASS','location_id':base['location_id'],'source':'fixture','html_sha256':runner.sha(embed.read_text()),'embed_urls':['https://example.com/app']},'embed_config':{'iframe_id':'demo-frame','approved_html_sha256':runner.sha(embed.read_text()),'height_px':520},'embed_placement':{'section_id':'s','row_id':'r','column_id':'c'}}
 yield 'checkout_wrap','checkout.wrap_native',{**base,'before_file':str(html),'before_marker':'Approved fixture','seo':seo}
 from test_checkout_ui import inputs as checkoutui
 yield 'checkout_ui','checkout.configure_ui',checkoutui()
 from test_pages_checkout import inputs as checkout,capture
 cap=root/'capture.json';cap.write_text(json.dumps(capture()))
 for op in ('checkout.configure_native','checkout.one_click_upsell'):
  data=checkout();data['adapter_capture']=str(cap);yield op,op,data
 yield 'upsell_options','checkout.one_click_upsell',{**base,'checkout_contract':checkout()['checkout_contract']|{'location_id':base['location_id']},'options':profile}


def compiled_cases(root):
    for key,operation,inputs in native_cases(root):
        job=runner.validate_job(recipe_cli.compile_recipe(operation,inputs),Path('.'))
        yield key,operation,inputs,job


def literal_action(expression):
    if isinstance(expression,ast.Constant) and isinstance(expression.value,str):
        return {expression.value}
    if isinstance(expression,ast.IfExp):
        return literal_action(expression.body) | literal_action(expression.orelse)
    return set()


class CompleteNativeProviderBoundaries(unittest.TestCase):
    def test_samples_cover_all_current_concrete_compiler_actions(self):
        with tempfile.TemporaryDirectory() as directory:
            rows=list(compiled_cases(Path(directory)))
        covered={step['action'] for _,_,_,job in rows for step in job['steps']}
        tree=ast.parse(Path(recipe_cli.__file__).read_text())
        named=set()
        for node in ast.walk(tree):
            if (isinstance(node,ast.Call) and isinstance(node.func,ast.Name)
                    and node.func.id=='add' and node.args):
                named |= literal_action(node.args[0])
        self.assertTrue(named <= covered,named-covered)
        self.assertEqual(len(covered),78,'Update the bounded fixtures for newly added dynamic compiler actions')
        self.assertEqual(len(rows),106)

    def test_no_current_native_job_delegates_to_status_only_api_or_extension_callback(self):
        with tempfile.TemporaryDirectory() as directory:
            for key,operation,inputs,job in compiled_cases(Path(directory)):
                objects=([{'kind':CREATE_ROOTS[operation],'id':'FIXTURE_OBJECT'}]
                         if operation in CREATE_ROOTS else [])
                for script,extension in ((True,False),(False,True)):
                    api=Mock(return_value={'status':'API_STEPS_COMPLETE',
                        'location_id':inputs['location_id'],'objects':objects})
                    browser=Mock(return_value={'status':'EDITOR_STEPS_COMPLETE',
                        'location_id':inputs['location_id'],'objects':objects})
                    probe=probes(operation,inputs,script=script,extension=extension)
                    if extension:probe['api_capabilities']={}
                    with self.subTest(case=key,script=script),tempfile.TemporaryDirectory() as evidence, \
                         patch.object(host,'run_on_page',return_value={'status':'NEEDS_VERIFICATION'}):
                        result=host.run_recipe(operation,inputs,probe,evidence,input_dir='.',
                            page=object() if script else None,
                            executors={'public_api':api,'openclaw_extension':browser})
                        api.assert_not_called();browser.assert_not_called()
                        self.assertFalse(Path(evidence,'provider-state.json').exists(),result)
                        self.assertNotIn(result['status'],
                            ('API_STEPS_COMPLETE','EDITOR_STEPS_COMPLETE','ALREADY_EXECUTED'),result)


def split_jobs():
    from test_split_finish import inputs as finish_inputs
    from test_split_stats import inputs as stats_inputs
    finish = runner.validate_job(recipe_cli.compile_recipe('funnels.split_finish', finish_inputs()), Path('.'))
    stats = runner.validate_job(recipe_cli.compile_recipe('funnels.split_stats', stats_inputs()), Path('.'))
    return finish, stats


def finish_result(job, kept_page_id=None):
    data = job['steps'][0]['payload']
    expected = data['control_page_id'] if data['keep'] == 'A' else data['variant_page_id']
    return {'status': 'SPLIT_FINISHED_AND_REOPENED', 'editor_url': data['start_url'],
            'kept': data['keep'], 'kept_page_id': expected if kept_page_id is None else kept_page_id,
            'configuration_sha256': split_finish.configuration_hash(data),
            'independent_readback': 'VERIFIED', 'functional_verified': False}


def stats_result(job, numbers=None):
    data = job['steps'][0]['payload']
    return {'status': 'SPLIT_STATS_READ', 'editor_url': data['start_url'],
            'numbers': numbers if numbers is not None else [
                {'version': 'A', 'visits': 700, 'sign_ups': 70},
                {'version': 'B', 'visits': 1234, 'sign_ups': None}],
            'read_at': '2026-12-22T12:00:00Z', 'source': 'convert_and_flow',
            'configuration_sha256': split_finish.configuration_hash(data),
            'independent_readback': 'VERIFIED', 'functional_verified': False}


def journal_for(job, result):
    step = job['steps'][0]
    return {'fingerprint': runner.sha(json.dumps(job, sort_keys=True)), 'location_id': job['location_id'],
            'status': 'NEEDS_VERIFICATION', 'current_step': step['id'], 'current_step_status': 'FINISHED',
            'results': [{'id': step['id'], 'action': step['action'], 'result': result}],
            'verification_required': [step['id']]}


class SplitReplayResultValidation(unittest.TestCase):
    def test_finish_and_stats_results_validate_and_replay(self):
        finish, stats = split_jobs()
        for job, result in ((finish, finish_result(finish)), (stats, stats_result(stats))):
            step = job['steps'][0]
            with self.subTest(action=step['action']):
                self.assertEqual(result, editor_replay._result(step, result, job))
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory, 'state.json')
                    path.write_text(json.dumps(journal_for(job, result)))
                    replay = editor_replay.completed_editor_replay(path, job, journal_for(job, result)['fingerprint'])
                self.assertEqual('NEEDS_VERIFICATION', replay['status'])
                self.assertEqual([result], [row['result'] for row in replay['results']])
                self.assertEqual([step['id']], replay['verification_required'])

    def test_kept_version_must_match_the_requested_plan(self):
        finish, _ = split_jobs()
        step = finish['steps'][0]
        self.assertEqual(finish_result(finish), editor_replay._result(step, finish_result(finish), finish))
        from test_split_finish import inputs as finish_inputs
        keep_a = runner.validate_job(recipe_cli.compile_recipe('funnels.split_finish', finish_inputs(keep='A')), Path('.'))
        step_a = keep_a['steps'][0]
        self.assertEqual(('A', 'CONTROL'), (finish_result(keep_a)['kept'], finish_result(keep_a)['kept_page_id']))
        self.assertEqual(finish_result(keep_a), editor_replay._result(step_a, finish_result(keep_a), keep_a))
        with self.assertRaises(runner.Stop):
            editor_replay._result(step_a, finish_result(keep_a, 'VARIANT'), keep_a)
        for changes in ({'kept': 'A'}, {'kept_page_id': 'CONTROL'}, {'kept_page_id': 'OTHER'},
                        {'status': 'SPLIT_VARIANT_SAVED_AND_REOPENED'},
                        {'editor_url': 'https://app.convertandflow.com/v2/location/LOC/dashboard'},
                        {'configuration_sha256': '0' * 64}, {'independent_readback': 'REQUIRED'},
                        {'functional_verified': True}, {'extra': 1}):
            bad = {**finish_result(finish), **changes}
            with self.subTest(changes=changes), self.assertRaises(runner.Stop):
                editor_replay._result(step, bad, finish)
        missing = {key: value for key, value in finish_result(finish).items() if key != 'kept'}
        with self.assertRaises(runner.Stop):
            editor_replay._result(step, missing, finish)

    def test_stats_numbers_must_be_two_readable_version_rows_or_null(self):
        _, stats = split_jobs()
        step = stats['steps'][0]
        for numbers in ([{'version': 'A', 'visits': None, 'sign_ups': None},
                         {'version': 'B', 'visits': 0, 'sign_ups': 12}],
                        [{'version': 'A', 'visits': 700, 'sign_ups': 70},
                         {'version': 'B', 'visits': 1234, 'sign_ups': 112}]):
            with self.subTest(numbers=numbers):
                result = stats_result(stats, numbers)
                self.assertEqual(result, editor_replay._result(step, result, stats))
        for changes in (
                {'status': 'SPLIT_FINISHED_AND_REOPENED'},
                {'source': 'given_by_owner'}, {'source': 'not_counted'},
                {'read_at': '2026-12-22'}, {'read_at': None},
                {'configuration_sha256': '0' * 64}, {'independent_readback': 'REQUIRED'},
                {'functional_verified': True},
                {'numbers': [{'version': 'A', 'visits': 1, 'sign_ups': 1}]},
                {'numbers': [{'version': 'B', 'visits': 1, 'sign_ups': 1},
                             {'version': 'A', 'visits': 1, 'sign_ups': 1}]},
                {'numbers': [{'version': 'A', 'visits': -1, 'sign_ups': 1},
                             {'version': 'B', 'visits': 1, 'sign_ups': 1}]},
                {'numbers': [{'version': 'A', 'visits': True, 'sign_ups': 1},
                             {'version': 'B', 'visits': 1, 'sign_ups': 1}]},
                {'numbers': [{'version': 'A', 'visits': '700', 'sign_ups': 1},
                             {'version': 'B', 'visits': 1, 'sign_ups': 1}]},
                {'numbers': [{'version': 'A', 'visits': 1, 'sign_ups': 1, 'extra': 1},
                             {'version': 'B', 'visits': 1, 'sign_ups': 1}]},
                {'extra': 1}):
            bad = {**stats_result(stats), **changes}
            with self.subTest(changes=changes), self.assertRaises(runner.Stop):
                editor_replay._result(step, bad, stats)
        missing = {key: value for key, value in stats_result(stats).items() if key != 'read_at'}
        with self.assertRaises(runner.Stop):
            editor_replay._result(step, missing, stats)

    def test_replay_refuses_a_tampered_split_journal(self):
        finish, stats = split_jobs()
        for job, result in ((finish, finish_result(finish)), (stats, stats_result(stats))):
            step = job['steps'][0]
            journal = journal_for(job, {**result, 'configuration_sha256': '0' * 64})
            with self.subTest(action=step['action']), tempfile.TemporaryDirectory() as directory:
                path = Path(directory, 'state.json')
                path.write_text(json.dumps(journal))
                with self.assertRaises(runner.Stop):
                    editor_replay.completed_editor_replay(path, job, journal['fingerprint'])


if __name__=='__main__':unittest.main()
