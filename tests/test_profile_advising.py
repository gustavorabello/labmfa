import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import build
from plugins.labmfa_profiles import ProfileRenderer
import profile_advising as advising
from profile_policy import can_link_supervision, list_roster_records


class SupervisionTests(unittest.TestCase):
    def test_profile_includes_all_completed_work_and_counts_each_person_once(self):
        content = advising.INDEX_PATH.parents[1]
        page = SimpleNamespace(slug='person/gustavoRabello', settings={'PATH': content}, _content='')
        section = ProfileRenderer(page).students()
        alumni = section.select_one('[data-status="alumni"]')
        index = json.loads(advising.INDEX_PATH.read_text(encoding='utf-8'))
        groups = index['advisors']['gustavoRabello']['groups']
        people = set()
        for group in groups:
            if group['status'] != 'alumni':
                continue
            names = {r['slug']: r['name'] for r in group['records']}
            people.update(names)
            listing = alumni.find('h4', title=group['label']).find_next_sibling('ul')
            self.assertEqual([n.text for n in listing.select('.person-student-name')], list(names.values()))
            if group['category'] == 'tcc':
                self.assertIn('person-student-scroll', listing['class'])
                self.assertEqual(listing['tabindex'], '0')
                self.assertEqual(listing['aria-label'], group['label'])
        self.assertEqual(alumni.select_one('.person-student-count').text, str(len(people)))
        for link in section.select('a.person-student'):
            slug = link['href'].strip('/').split('/')[-1]
            self.assertTrue((advising.PERSON_DIR / (slug + '.rst')).is_file(), slug)

        for name in ('Eduardo Vitral Freigedo Rodrigues', 'Erik Gros', 'Leandro Marques dos Santos'):
            row = alumni.find('span', string=name).find_parent('li')
            self.assertIsNone(row.find('a'))
        self.assertIsNotNone(alumni.select_one('a[href="/person/joseLagesSilvaNeto/"]'))
        self.assertIsNotNone(alumni.select_one('a[href="/person/annaBarbaraSerejoCoimbra/"]'))

        leandro = [node.find_parent('li') for node in
                   section.find_all('span', string='Leandro Marques dos Santos')]
        self.assertEqual([(row.find_previous('h4').contents[0], row.select_one('.person-student-meta').text)
                          for row in leandro], [('M.Sc.', '2020'), ('TCC', '2018')])
        self.assertTrue(all(row.find('a') is None for row in leandro))

    def test_cancelled_doctorate_is_neither_current_nor_completed(self):
        student = dict(type='student', name='Santos, Leandro Marques dos', level='phd',
                       status='cancelled', year=2025, note='Orientação de Anjos, G. R.',
                       _source_relative='students/phd/cancelled/leandroMarques_phd2025.yaml')
        with patch.object(build, 'load_academic_sources', return_value=[student]):
            self.assertEqual(advising.academic_records()['gustavoRabello'], [])
            self.assertEqual(build.load_student_records(), ([], []))

    def test_external_degree_does_not_recreate_a_profile_or_directory_entry(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            people = root / 'person'
            people.mkdir()
            students = root / 'students/masters'
            students.mkdir(parents=True)
            (students / 'msc.yaml').write_text(
                'type: "student"\nstatus: "completed"\nlevel: "masters"\nyear: 2015\n'
                'name: "Vitral Freigedo Rodrigues, Eduardo"\nnote: "Advisor: Anjos, G. R."\n'
                'school: "Universidade do Estado do Rio de Janeiro"\n'
            )
            (root / 'thesis.rst').touch()
            self.enterContext(patch.multiple(
                build, PERSON_DIR=people, ACADEMIC_SOURCES_DIR=root, DOCUMENTS_DIR=root))
            self.enterContext(patch.multiple(
                advising, PERSON_DIR=people, INDEX_PATH=root / 'index.json',
                THESIS_PATH=root / 'thesis.rst', PERSONAL_SITE_DIR=root))

            advising.update_profile_advising()
            student, = advising.academic_records()['gustavoRabello']
            build.assign_profile_slugs([student])
            build.ensure_missing_student_profiles([student])
            self.assertEqual(list(people.iterdir()), [])
            self.assertEqual(list_roster_records([student], people), [])
            data = json.loads(advising.INDEX_PATH.read_text())
            record, = data['advisors']['gustavoRabello']['groups'][0]['records']
            self.assertEqual(record['slug'], 'eduardoVitralFreigedoRodrigues')
            self.assertEqual(record['profile_kind'], 'none')
            self.assertFalse(record['profile_registered'])
            self.assertFalse(advising.update_profile_advising()['changed'])

    def test_link_requires_an_available_ufrj_record_or_lab_profile(self):
        ufrj = [{'school': 'UFRJ'}]
        other = [{'school': 'UERJ'}]
        record = ':profile_kind: academic-record\n'
        self.assertTrue(can_link_supervision(record, ufrj))
        self.assertFalse(can_link_supervision(record, other))
        self.assertTrue(can_link_supervision(':labmfa_member: yes\n', other))
        self.assertFalse(can_link_supervision(':labmfa_member: no\n', other))
        self.assertFalse(can_link_supervision('', ufrj))
        self.assertFalse(can_link_supervision(':status: draft\n', ufrj))
