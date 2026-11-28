import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build


class AcademicAuthorTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        sources = Path(directory.name)
        self.people = sources / 'people'
        self.people.mkdir()
        self.slug = 'jorgeAngelAguileraLiendo'
        self.name = 'Jorge Angel Aguilera Liendo'
        self.byline = 'Aguilera, Jorge A.'
        self.enterContext(patch.object(build, 'ACADEMIC_SOURCES_DIR', sources))
        self.enterContext(patch.object(build, 'existing_profile_names',
                                       return_value={self.slug: self.name}))

    def write_person(self, person_id, name, aliases=()):
        text = f'type: "person"\nid: "{person_id}"\ncanonical_name: "{name}"\n'
        if aliases:
            text += 'aliases:\n' + ''.join(f'  - "{alias}"\n' for alias in aliases)
        (self.people / f'{person_id}.yaml').write_text(text, encoding='utf-8')

    def test_publication_follows_edits_to_academicdb_alias(self):
        self.write_person('jorge', self.name)
        entry = {'author': self.byline + ' and Anjos, Gustavo R.'}

        def listed():
            profiles = build.load_author_profiles()

            def matches(author):
                return build.is_student_author(self.slug, self.name, author,
                                               author_profiles=profiles)

            articles, _, _ = build.match_student_publications(matches, [entry], [], [])
            return articles

        self.assertEqual(listed(), [])
        self.write_person('jorge', self.name, [self.byline])
        self.assertEqual(listed(), [entry])
        self.write_person('jorge', self.name)
        self.assertEqual(listed(), [])

    def test_shared_signature_cannot_be_attributed_by_initials(self):
        byline = 'Liendo, J.'
        self.write_person('jorge', self.name, [byline])
        self.write_person('julia', 'Julia Liendo', [byline])
        self.assertTrue(build.is_student_author(self.slug, self.name, byline))
        self.assertFalse(build.is_student_author(self.slug, self.name, byline,
                                                 author_profiles=build.load_author_profiles()))
