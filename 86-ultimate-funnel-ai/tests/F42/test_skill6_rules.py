"""F42-A4: plain_names through Skill 6's intake and validate_job, the code block name, and untouched files.

The Skill 6 modules are loaded by path from this repository's 06-ghl-install-pages folder; nothing here
imports a browser, reads a credential or calls a provider.
"""
import hashlib
import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
TOOLS = REPO / '06-ghl-install-pages' / 'tools'
RECIPES = TOOLS / 'playwright_recipes'
for entry in (str(RECIPES), str(TOOLS)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import recipe_cli  # noqa: E402
import skill6_playwright as runner  # noqa: E402

BASE_JOB = {'location_id': 'LOC', 'location_name': 'Example Company',
            'start_url': 'https://app.convertandflow.com/v2/location/LOC/funnels-websites/funnels'}
UNTOUCHED = {
    'ghl_inventory.py': 'd388d2366363cd5f4286cd353188b5476561f45a715dbbb46c7f0abc6f124f55',
    'ghl_builder.py': 'aeecd6df8d91bfffc1b5a1d976105d686143da2354c15f7bde8c0b36b00828c2',
}
OLDEST_VERSION = (27, 1, 121)  # Skill 6 when F42 was built; the integrator bumps it from there


class PlainNamesTests(unittest.TestCase):
    def folder_job(self, **names):
        data = {'container_name': 'Evening class', 'page_name': 'Solo owners', 'path': '/solo',
                'file': 'page.html', 'marker': 'Welcome', 'seo': {
                    'title': 'Evening class', 'description': 'Outline your book in one evening.',
                    'keywords': ['book class', 'evening class', 'outline'], 'author': 'Example Company', 'canonical': 'https://www.example.com/solo', 'canonical_host': 'www.example.com',
                    'page_copy': 'book class evening class outline Welcome', 'author_source': 'founder', 'keyword_source': 'research'}}
        data.update(names)
        return recipe_cli.compile_recipe('funnels.create', {**BASE_JOB, **data})

    def test_without_plain_names_every_object_name_keeps_the_zhc_prefix_as_on_main(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'page.html').write_text('<p>Welcome</p>')
            job = runner.validate_job(self.folder_job(), Path(folder))
        names = {s['action']: s.get('name') for s in job['steps'] if s['action'] in ('container', 'page', 'html')}
        self.assertEqual('ZHC Evening class', names['container'])
        self.assertEqual('ZHC Solo owners', names['page'])
        form = runner.validate_job(recipe_cli.compile_recipe('forms.create', {**BASE_JOB, 'name': 'Class sign-up'}),
                                   Path('.'))
        self.assertEqual('ZHC Class sign-up', form['steps'][0]['name'])

    def test_with_plain_names_true_funnel_page_and_form_names_stay_as_given_and_intake_lets_it_in(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'page.html').write_text('<p>Welcome</p>')
            compiled = self.folder_job(plain_names=True)
            self.assertIs(True, compiled['plain_names'])
            job = runner.validate_job(compiled, Path(folder))
        names = {s['action']: s['name'] for s in job['steps'] if s['action'] in ('container', 'page')}
        self.assertEqual({'container': 'Evening class', 'page': 'Solo owners'}, names)
        form = runner.validate_job(recipe_cli.compile_recipe('forms.create',
                                   {**BASE_JOB, 'name': 'Class sign-up', 'plain_names': True}), Path('.'))
        self.assertEqual('Class sign-up', form['steps'][0]['name'])

    def test_any_other_value_of_plain_names_is_refused(self):
        for value in (False, 'yes', 1, None, [], {}):
            with self.subTest(value=value), self.assertRaises(runner.Stop):
                runner.validate_job(self.folder_job(plain_names=value), Path('.'))

    def test_a_code_block_name_is_zhc_code_and_the_block_id_either_way(self):
        for plain in (None, True):
            with self.subTest(plain_names=plain), tempfile.TemporaryDirectory() as folder:
                Path(folder, 'page.html').write_text('<p>Welcome</p>')
                data = {**BASE_JOB, 'container_name': 'Evening class', 'page_name': 'Solo owners', 'path': '/solo',
                        'file': 'page.html', 'marker': 'Welcome', 'code_id': 'solo-b01', 'seo': {
                            'title': 'Evening class', 'description': 'Outline your book in one evening.',
                            'keywords': ['book class', 'evening class', 'outline'], 'author': 'Example Company',
                            'canonical': 'https://www.example.com/solo', 'canonical_host': 'www.example.com',
                            'page_copy': 'book class evening class outline Welcome', 'author_source': 'founder', 'keyword_source': 'research'}}
                if plain:
                    data['plain_names'] = True
                job = runner.validate_job(recipe_cli.compile_recipe('funnels.create', data), Path(folder))
                html = next(s for s in job['steps'] if s['action'] == 'html')
                self.assertEqual('solo-b01', html['id'])
                self.assertIn('"ZHC Code " + step["id"]', (RECIPES / 'skill6_playwright.py').read_text())
        # the name Skill 6 fills into the code block's Element name textbox is ZHC Code plus the id in every branch
        source = (RECIPES / 'skill6_playwright.py').read_text()
        self.assertEqual(3, source.count('"ZHC Code " + step'))

    def test_community_and_assessment_names_keep_the_prefix_with_plain_names(self):
        data = {**BASE_JOB, 'community': {'name': 'Owners club', 'slug': 'owners-club'}}
        compiled = recipe_cli.compile_recipe('communities.create', {**data, 'plain_names': True})
        self.assertIs(True, compiled['plain_names'])
        for kind, name in (('survey', 'Readiness check'), ('quiz', 'Scorecard')):
            op = 'surveys.create' if kind == 'survey' else 'quizzes.create'
            with self.subTest(kind=kind):
                data = {**BASE_JOB, 'name': name, 'plain_names': True}
                if kind == 'quiz':
                    data['fixture'] = True
                job = runner.validate_job(recipe_cli.compile_recipe(op, data), Path('.'))
                self.assertEqual('ZHC ' + name, job['steps'][0]['name'])

    def test_shared_skill6_files_are_unchanged_and_the_version_marker_is_sound(self):
        for name, wanted in UNTOUCHED.items():
            with self.subTest(file=name):
                self.assertEqual(wanted, hashlib.sha256((TOOLS / name).read_bytes()).hexdigest())
        skill6 = REPO / '06-ghl-install-pages'
        version = (skill6 / 'skill-version.txt').read_text(encoding='utf-8').removesuffix('\n')
        self.assertRegex(version, r'\Av(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}\Z', 'skill-version.txt is not vMAJOR.MINOR.PATCH')
        self.assertGreaterEqual(tuple(int(part) for part in version[1:].split('.')), OLDEST_VERSION, 'Skill 6 went back a version')
        frontmatter = (skill6 / 'SKILL.md').read_text(encoding='utf-8').split('\n---\n')[0]
        stated = {value.strip(' "\'') for value in re.findall(r'(?m)^[ \t]*version:(.*)$', frontmatter)}
        # the line is nested under metadata:, which scripts/batch-prep.sh does not rewrite: bump it by hand with the file
        self.assertEqual({version}, stated, "SKILL.md's version line and skill-version.txt disagree: bump both")


if __name__ == '__main__':
    unittest.main()
