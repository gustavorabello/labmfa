import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import build
from scripts.import_bodstein_lattes import LATTES_ID, parse_cv


class BodsteinBibliographyTests(unittest.TestCase):
    def test_separate_sections_and_preserve_ampersands(self):
        html = f"""
        <h2 class="nome">Gustavo Cesar Rachid Bodstein</h2>
        <li>Endereço para acessar este CV: http://lattes.cnpq.br/{LATTES_ID}</li>
        <li>Última atualização do currículo em 01/06/2026</li>
        <div id="artigos-completos"><div class="cita-artigos">Artigos completos publicados em periódicos</div>
          <div class="artigo-completo"><div class="layout-cell-11">
            <span class="informacao-artigo" data-tipo-ordenacao="ano">2021</span>
            Bodstein, G. . Gas &amp; liquid. Computers &amp; Fluids, v. 2, n.1, p. 7-9, 2021.
            <span class="citacoes" cvuri="?volume=2&amp;titulo=Gas &amp; liquid&amp;nomePeriodico=Computers &amp; Fluids"></span>
          </div></div></div>
        <div class="cita-artigos">Trabalhos completos publicados em anais de congressos</div>
        <div class="layout-cell-11">Bodstein, G. . A paper. In: Event, 2020, Rio. Proceedings. p. 1-3.</div>
        <div class="cita-artigos">Resumos publicados em anais de congressos</div>
        <div class="layout-cell-11">Bodstein, G. . An abstract. In: Event, 2018, Rio. Proceedings.</div>
        <div class="cita-artigos">Produção técnica</div><div class="layout-cell-11">Unrelated</div>
        """
        catalog = parse_cv(html)
        groups = catalog['publications']
        self.assertEqual(catalog['updated'], '2026-06-01')
        self.assertEqual(groups['journal'][0], dict(authors=['Bodstein, G.'], title='Gas & liquid',
                         journal='Computers & Fluids', year=2021, volume='2', number='1', pages='7-9'))
        self.assertEqual([r['title'] for r in groups['conference']], ['A paper'])
        self.assertEqual([r['title'] for r in groups['abstract']], ['An abstract'])

    def test_merge_prefers_academicdb_and_limits_profile_distribution(self):
        author = 'Bodstein, Gustavo C. R.'
        student = 'Silva, Maria T.'
        external = 'Rocha, Carlos A.'
        names = {build.BODSTEIN_SLUG: 'Gustavo Cesar Rachid Bodstein',
                 'maria': 'Maria Tereza Silva', 'carlos': 'Carlos Alberto Rocha'}
        record = dict(authors=[author, student, external], title='Flow study', year=2021, doi='10.1234/one')
        groups = dict(journal=[dict(record, title='Older title'), dict(record, title='Second study', doi='')],
                      conference=[], abstract=[])
        canonical = build.academic_publication_entry(dict(record, id='doc', _source_path='academic'))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'catalog.json'
            path.write_text(json.dumps(dict(publications=groups)), encoding='utf-8')
            with patch.object(build, 'BODSTEIN_CATALOG', path), patch.object(build, 'existing_profile_names', return_value=names):
                profiles = build.profile_publication_lists(([canonical], [], []), {'maria'}, {})
        for slug in (build.BODSTEIN_SLUG, 'maria'):
            self.assertEqual([p['title'] for p in profiles[slug][0]], ['Flow study', 'Second study'])
        self.assertEqual(profiles['carlos'][0], [])
