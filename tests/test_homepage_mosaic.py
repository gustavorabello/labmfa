import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bs4 import BeautifulSoup
from PIL import Image


PROJECT = Path(__file__).resolve().parents[1]


class HomepageMosaicTests(unittest.TestCase):
    def test_production_build_tracks_new_profile_and_replaced_photo(self):
        with tempfile.TemporaryDirectory() as folder:
            content = Path(folder) / 'content'
            output = Path(folder) / 'output'
            profiles = content / 'pages/person'
            photos = content / 'images/person'
            profiles.mkdir(parents=True)
            photos.mkdir(parents=True)
            article = content / 'category/main.rst'
            article.parent.mkdir()
            article.write_text(
                'Team\n====\n\n:date: 2026-01-01\n\n'
                '.. raw:: html\n   :file: ../images/team-mosaic.html\n'
            )

            def build_homepage():
                subprocess.run(
                    [sys.executable, '-m', 'pelican', str(content), '-o', str(output),
                     '-s', str(PROJECT / 'publishconf.py')],
                    cwd=PROJECT, check=True, stdout=subprocess.PIPE,
                )
                return BeautifulSoup((output / 'index.html').read_bytes(), 'html.parser')

            selector = '.labmfa-team-mosaic__person[href="/person/researcher/"] img'
            self.assertIsNone(build_homepage().select_one(selector))
            (profiles / 'researcher.rst').write_text(
                'Researcher\n==========\n\n:date: 2026-01-01\n'
                ':slug: person/researcher\n:profile_registration: registered\n\n'
                '.. image:: {static}/images/person/researcher.jpg\n'
            )
            photo = photos / 'researcher.jpg'
            Image.new('RGB', (16, 16), 'blue').save(photo)
            first_url = build_homepage().select_one(selector)['src']
            Image.new('RGB', (16, 16), 'green').save(photo)
            second_url = build_homepage().select_one(selector)['src']
            self.assertNotEqual(first_url, second_url)
            self.assertEqual(second_url.partition('?')[0], '/images/person/researcher.jpg')
            self.assertEqual((output / 'images/person/researcher.jpg').read_bytes(),
                             photo.read_bytes())
            self.assertEqual(build_homepage().select_one(selector)['src'], second_url)
