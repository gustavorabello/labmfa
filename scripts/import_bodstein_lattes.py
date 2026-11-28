"""Extract Bodstein's bibliography from a saved public Lattes HTML page."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import unquote_plus, urlsplit

from bs4 import BeautifulSoup

CATALOG = Path(__file__).resolve().parents[1] / 'content/data/bodstein-lattes.json'
LATTES_ID = '2144099604046702'
SECTIONS = {
    'Artigos completos publicados em periódicos': 'journal',
    'Trabalhos completos publicados em anais de congressos': 'conference',
    'Resumos publicados em anais de congressos': 'abstract',
}


def parse_publication(row, kind):
    if kind == 'journal':
        year = row.select_one('[data-tipo-ordenacao="ano"]').get_text(strip=True)
        query = urlsplit(row.select_one('.citacoes')['cvuri']).query
        # Lattes leaves literal ampersands in titles such as COMPUTERS & FLUIDS.
        fields = dict(part.split('=', 1) for part in re.split(r'&(?=\w+=)', query))
        fields = {key: unquote_plus(value) for key, value in fields.items()}
        for tag in row.select('.informacao-artigo, .citacoes, sup'):
            tag.decompose()
    text = ' '.join(row.get_text(' ', strip=True).split())
    byline, separator, reference = text.partition(' . ')
    authors = [author.strip() for author in byline.split(';') if author.strip()]
    if not separator or not authors:
        raise ValueError(f'Missing author/title boundary in {text!r}')
    if kind == 'journal':
        title = fields['titulo']
        if not reference.startswith(title):
            raise ValueError(f'Journal title differs from its citation: {title!r}')
        record = dict(journal=fields['nomePeriodico'], volume=fields.get('volume'),
                      number=fields.get('issue'), doi=fields.get('doi'))
        issue = re.search(r',\s*n\.\s*([^,]+),\s*p\.', reference)
        if issue and not record['number']:
            record['number'] = issue[1]
        pages = re.search(r',\s*p\.\s*([^,]+),\s*' + re.escape(year) + r'\.?$', reference)
    else:
        title, separator, proceedings = reference.partition('. In: ')
        event = re.fullmatch(r'(.*?),\s*((?:19|20)\d{2}),\s*(.+)', proceedings)
        if not separator or not event:
            raise ValueError(f'Missing proceedings or event year in {reference!r}')
        venue, year, details = event.groups()
        record = dict(booktitle=venue.rstrip(' ,'), address=details.split('. ', 1)[0].rstrip(' ,.'))
        pages = re.search(r'\bp\.\s*([\d-]+)\.?$', details)
        link = row.select_one('a.icone-doi[href]')
        if link:
            record['doi'] = urlsplit(link['href']).path.lstrip('/')
    if pages:
        record['pages'] = pages[1]
    return dict(authors=authors, title=title.rstrip(' ,.'), year=int(year),
                **{key: value for key, value in record.items() if value})


def parse_cv(html):
    soup = BeautifulSoup(html, 'html.parser')
    public_url = f'https://lattes.cnpq.br/{LATTES_ID}'
    identity = soup.select_one('h2.nome')
    address = soup.find(string=re.compile(r'Endereço para acessar este CV:.*' + LATTES_ID + r'\b'))
    if not address or not identity or identity.get_text(strip=True) != 'Gustavo Cesar Rachid Bodstein':
        raise ValueError('Expected the public Lattes CV of Gustavo Cesar Rachid Bodstein.')
    updated = soup.find(string=re.compile(r'Última atualização do currículo em'))
    date = datetime.strptime(updated.strip().split()[-1], '%d/%m/%Y').date()
    groups = {}
    for heading in soup.select('.cita-artigos'):
        kind = SECTIONS.get(heading.get_text(' ', strip=True))
        if not kind:
            continue
        if kind == 'journal':
            rows = heading.parent.select('.artigo-completo .layout-cell-11')
        else:
            rows = []
            for sibling in heading.find_next_siblings():
                classes = sibling.get('class', ())
                if 'cita-artigos' in classes:
                    break
                if 'layout-cell-11' in classes:
                    rows.append(sibling)
        if not rows or kind in groups:
            raise ValueError(f'Unexpected Lattes section: {kind}')
        groups[kind] = [parse_publication(row, kind) for row in rows]
    if set(groups) != set(SECTIONS.values()):
        raise ValueError('The saved CV is missing a bibliography section.')
    return dict(lattes_url=public_url, updated=date.isoformat(), publications=groups)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('html', type=Path)
    args = parser.parse_args()
    catalog = parse_cv(args.html.read_bytes())
    with NamedTemporaryFile('w', encoding='utf-8', dir=CATALOG.parent, delete=False) as output:
        json.dump(catalog, output, indent=2, ensure_ascii=False)
        output.write('\n')
    Path(output.name).replace(CATALOG)
    print(', '.join(f'{len(rows)} {kind}' for kind, rows in catalog['publications'].items()))


if __name__ == '__main__':
    main()
