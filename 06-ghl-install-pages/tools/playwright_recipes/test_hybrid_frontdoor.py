import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from playwright_recipes import host
from playwright_recipes.recipe_cli import compile_recipe
from playwright_recipes.skill6_playwright import Stop

BASE = {'location_id': 'loc', 'location_name': 'Location', 'start_url': 'https://example.com'}
PLACE = {'section_id': 'section', 'row_id': 'row', 'column_id': 'column'}


class HybridFrontdoorTests(unittest.TestCase):
  def test_layout_boundary_and_refusal(self):
      for count in range(1, 7):
          steps = compile_recipe('pages.layout', {**BASE, 'layout': {'section_id': 'section', 'columns': count}})['steps']
          assert steps[0]['layout']['columns'] == count
      for count in (0, 7, True):
          with self.assertRaises(Stop):
              compile_recipe('pages.layout', {**BASE, 'layout': {'section_id': 'section', 'columns': count}})


  def test_native_order_and_placement_preserved(self):
      index = {'section_id': 'section', 'row_id': 'row', 'column_index': 1, 'expected_columns': 2}
      result = compile_recipe('checkout.wrap_native', {**BASE, 'before_file': 'before.html', 'before_marker': 'before',
          'before_placement': PLACE, 'checkout': {'mode': 'One-step', 'placement': index},
          'after_file': 'after.html', 'after_marker': 'after', 'after_placement': PLACE, 'seo': {}})
      assert [step['action'] for step in result['steps']] == ['html', 'checkout', 'html', 'seo']
      assert [step['placement'] for step in result['steps'][:3]] == [PLACE, index, PLACE]


  def test_placement_refusal_and_policy(self):
      with self.assertRaises(Stop):
          compile_recipe('pages.install_code', {**BASE, 'file': 'x', 'marker': 'x', 'seo': {},
              'placement': {'section_id': 'section', 'row_id': 'row', 'column_index': 1}})
      with self.assertRaises(Stop):
          compile_recipe('checkout.wrap_native', {**BASE, 'before_file': 'x', 'before_marker': 'x',
              'checkout': {'processor': 'external'}, 'seo': {}})
      with self.assertRaises(Stop):
          compile_recipe('pages.install_embed', {**BASE, 'file': 'x', 'marker': 'x', 'seo': {},
              'embed_receipt': {'source': 'install external checkout', 'status': 'PASS', 'location_id': 'loc'}})


class PublicAtOnce(unittest.TestCase):
  """A page of a funnel with a domain is open to everyone without any press of Publish, so the owner's yes comes first."""
  def run_main(self, operation, inputs, answer, *more):
      with tempfile.TemporaryDirectory() as folder, \
              mock.patch('ghl_funnels_read.funnel_domain', side_effect=answer) as asked, \
              mock.patch.object(host, 'run_recipe', return_value={'status':'EDITOR_STEPS_COMPLETE'}) as ran, \
              contextlib.redirect_stdout(io.StringIO()) as said:
          files = []
          for name, value in (('inputs', inputs), ('probes', {})):
              path = Path(folder) / f'{name}.json'
              path.write_text(json.dumps(value))
              files += [f'--{name}', str(path)]
          code = host.main(['--operation', operation, *files, '--evidence-root', folder, *more])
      return code, json.loads(said.getvalue()), ran.called, asked

  def test_only_a_funnel_without_a_domain_or_the_owners_yes_lets_a_page_in(self):
      code_job = ('pages.install_code', {'location_id':'loc', 'start_url':'https://app.gohighlevel.com/location/loc/page-builder/page-1'})
      page_job = ('funnels.add_page', {'location_id':'loc', 'container_name':'Class'})
      for job, named in ((code_job, {'page_id':'page-1'}), (page_job, {'name':'Class'})):
          for answer in (lambda *a, **k: {'domain':True}, RuntimeError('HTTP 401')):
              code, said, ran, asked = self.run_main(*job, answer)
              self.assertEqual((2, 'OWNER_YES_REQUIRED', False), (code, said['status'], ran))
              asked.assert_called_once_with('loc', **named)
          self.assertEqual((0, True), self.run_main(*job, lambda *a, **k: {'domain':False})[::2])
          self.assertEqual((0, True), self.run_main(*job, RuntimeError('not asked'), '--owner-said-yes-public')[::2])
      self.assertTrue(self.run_main('forms.create', {'location_id':'loc'}, RuntimeError('not asked'))[2])
