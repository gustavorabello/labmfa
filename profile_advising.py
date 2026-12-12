"""Build a portable supervision index and factual academic record pages.

The index is committed alongside the site, so Pelican does not need AcademicDB.
Editorial profiles are never rewritten. Automatic undergraduate records are
kept outside the laboratory's published people directories.
"""

from collections import defaultdict
from datetime import date
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
from urllib.parse import urljoin

import build as sources
from profile_policy import (
    can_generate_student_page, is_academic_record, is_registered_profile, metadata_value,
)


BASE_DIR = Path(__file__).resolve().parent
PERSON_DIR = BASE_DIR / 'content/pages/person'
THESIS_PATH = BASE_DIR / 'content/pages/thesis.rst'
INDEX_PATH = BASE_DIR / 'content/data/person-advising.json'
SUPPLEMENTS_PATH = BASE_DIR / 'content/data/advising-supplements.json'
PERSONAL_SITE_DIR = Path(os.environ.get(
    'PERSONAL_SITE_DIR', str(BASE_DIR.parent / 'personal-site-pelican'))).expanduser()
PERSONAL_SITE_URL = 'https://gustavorabello.github.io/'
ADVISORS = {
    'gustavoRabello': ('Gustavo Rabello dos Anjos', 'anjos'),
    'gustavoBodstein': ('Gustavo Cesar Rachid Bodstein', 'bodstein'),
}
CATEGORIES = {'postdoc': 'postdoc', 'phd': 'phd', 'masters': 'msc', 'ic': 'ic'}
WORK_LABELS = {
    'phd': 'D.Sc. thesis',
    'msc': 'M.Sc. dissertation',
    'tcc': "Bachelor's final project (TCC)",
    'ic': 'Undergraduate scientific research (IC)',
    'postdoc': 'Postdoctoral research',
}
GROUPS = [
    ('current', 'postdoc', 'Postdoctoral researchers'),
    ('current', 'phd', 'D.Sc. students'),
    ('current', 'msc', 'M.Sc. students'),
    ('current', 'ic', 'Undergraduate scientific research (IC)'),
    ('current', 'tcc', 'Undergraduate final projects (TCC) in progress'),
    ('alumni', 'phd', 'D.Sc. alumni'),
    ('alumni', 'msc', 'M.Sc. alumni'),
    ('alumni', 'postdoc', 'Former postdoctoral researchers'),
    ('alumni', 'ic', 'Completed undergraduate scientific research (IC)'),
    ('alumni', 'tcc', 'Undergraduate final projects (TCC)'),
]


class Element:
    def __init__(self, tag='', attrs=None):
        self.tag = tag
        self.attrs = dict(attrs or [])
        self.children = []

    def has_class(self, name):
        return name in self.attrs.get('class', '').split()

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Element):
                yield from child.walk()

    def text(self, omit_class=''):
        if omit_class and self.has_class(omit_class):
            return ''
        return ''.join(child.text(omit_class) if isinstance(child, Element)
                       else child for child in self.children)

    def first(self, *, cls='', tag=''):
        return next((node for node in self.walk()
                     if (not cls or node.has_class(cls))
                     and (not tag or node.tag == tag)), None)


class ThesisHTMLParser(HTMLParser):
    """Read the existing raw-HTML thesis cards without another dependency."""
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
            'link', 'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = Element()
        self.stack = [self.root]
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        node = Element(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, value):
        self.stack[-1].children.append(value)


def compact(value):
    return ' '.join(str(value or '').split())


def verified_document_url(url):
    """Only advertise documents already present in the public content tree."""
    if not url or not url.startswith('/documents/'):
        return ''
    path = BASE_DIR / 'content' / url.lstrip('/')
    return url if path.is_file() else ''


def academic_records():
    result = {slug: [] for slug in ADVISORS}
    # Only reviewed TCC title pages may fill gaps in the catalog or identify
    # a completed supervision from an evidence-only entry.
    supplements = json.loads(SUPPLEMENTS_PATH.read_text(encoding='utf-8'))
    for entry in sources.load_academic_sources('students'):
        supplement = supplements.get(entry.get('id'), {})
        if entry.get('type') == 'student':
            entry = {**supplement, **entry}
        elif entry.get('type') == 'student_evidence' and supplement:
            entry = {**entry, **supplement}
        else:
            continue
        status = str(entry.get('status') or '').lower()
        if status not in {'ongoing', 'completed'}:
            continue
        level = str(entry.get('level') or '').lower()
        category = CATEGORIES.get(level)
        if level == 'undergraduate' and str(entry.get('work_type') or '').lower() == 'bachelorsthesis':
            category = 'tcc'
        if category is None:
            continue
        note = compact(entry.get('note'))
        normalized_note = sources.normalize_name(note)
        # Curated records name advisors in structured lists; older ones only in the note.
        supervisors = [sources.normalize_name(name)
                       for name in sources.supervisor_names(entry, 'supervisors')]
        co_supervisors = [sources.normalize_name(name)
                          for name in sources.supervisor_names(entry, 'co_supervisors')]
        for advisor_slug, (_, family_name) in ADVISORS.items():
            family_pattern = r'\b' + family_name + r'\b'
            listed_advisor = any(re.search(family_pattern, name) for name in supervisors)
            listed_coadvisor = any(re.search(family_pattern, name) for name in co_supervisors)
            if not (listed_advisor or listed_coadvisor
                    or re.search(family_pattern, normalized_note)):
                continue
            if listed_advisor or listed_coadvisor:
                explicit_coadvisor = listed_coadvisor and not listed_advisor
            else:
                # A list of "Advisors" does not establish a primary/secondary rank.
                explicit_coadvisor = re.search(
                    r'(?:co[ -]?advisor|co[ -]?supervisor|coorientador)[^:]*:\s*'
                    r'[^;]*' + family_pattern, note, re.I)
            result[advisor_slug].append({
                'name': sources.format_family_given_name(str(entry.get('name') or '')),
                'slug': '',
                'category': category,
                'status': 'current' if status == 'ongoing' else 'alumni',
                'year': str(entry.get('year') or ''),
                'title': str(entry.get('title') or ''),
                'role': 'coadvisor' if explicit_coadvisor else 'advisor',
                'school': str(entry.get('school') or entry.get('institution') or ''),
                'document_url': '',
                'supervision_note': note,
                'provenance': [{
                    'source': 'academicDB/sources/' + entry['_source_relative'],
                    'key': str(entry.get('bibtex_key') or entry.get('id') or ''),
                }],
            })
    return result


def thesis_records():
    result = {slug: [] for slug in ADVISORS}
    tree = ThesisHTMLParser(THESIS_PATH.read_text(encoding='utf-8')).root
    for group in (node for node in tree.walk() if node.has_class('thesis-group')):
        category = {'dsc': 'phd', 'msc': 'msc'}.get(group.attrs.get('data-degree'))
        if category is None:
            continue
        for year_node in (node for node in group.walk() if node.has_class('thesis-year')):
            year = compact(year_node.first(cls='thesis-year-label').text())
            for card in (node for node in year_node.walk() if node.has_class('thesis-card')):
                advisor_slug = next((slug for slug, (_, family) in ADVISORS.items()
                                     if card.attrs.get('data-advisor') == family), None)
                if advisor_slug is None:
                    continue
                author = card.first(cls='thesis-author')
                pdf = card.first(cls='thesis-pdf')
                url = pdf.attrs.get('href', '') if pdf else ''
                name = compact(author.text(omit_class='thesis-avatar'))
                profile_url = author.attrs.get('href', '')
                slug = profile_url.split('/person/', 1)[1].strip('/') if profile_url.startswith('/person/') else ''
                meta = card.first(cls='thesis-meta')
                role = 'coadvisor' if meta and re.search(r'co.?advisor', meta.text(), re.I) else 'advisor'
                result[advisor_slug].append({
                    'name': name,
                    'slug': slug,
                    'category': category,
                    'status': 'alumni',
                    'year': year,
                    'title': compact(card.first(tag='h3').text()),
                    'role': role,
                    'school': card.attrs.get('data-school', 'Universidade Federal do Rio de Janeiro'),
                    'document_url': verified_document_url(url),
                    'supervision_note': compact(meta.text()) if meta else '',
                    'provenance': [{
                        'source': 'content/pages/thesis.rst',
                        'key': url or name,
                    }],
                })
    return result


def assign_slugs(records):
    profiles = sources.existing_profile_names()
    used = {path.stem for path in PERSON_DIR.glob('*.rst')}
    for record in records:
        slug = record['slug'] or sources.profile_slug_for_name(record['name'], profiles)
        if not slug:
            slug = sources.camel_slug(record['name'], used)
            profiles[slug] = record['name']
        record['slug'] = slug
        if slug in profiles:
            record['name'] = profiles[slug]


def record_key(record):
    return record['slug'], record['category'], record['status'], record['year']


def existing_document_urls(records):
    """Resolve document filenames against existing and about-to-be-created pages."""
    profiles = sources.existing_profile_names()
    profiles.update({record['slug']: record['name'] for record in records})
    urls = {}
    for path in sorted(sources.DOCUMENTS_DIR.glob('*.pdf')):
        document_slug, category = sources.document_degree_info(path.name)
        if not category:
            continue
        slug = sources.profile_slug_for_document(document_slug, profiles)
        if slug:
            urls.setdefault(slug, {}).setdefault(category, '/documents/' + path.name)
    return urls


def merge_records(records):
    merged = {}
    for record in records:
        key = record_key(record)
        if key not in merged:
            merged[key] = record
            continue
        existing = merged[key]
        for evidence in record['provenance']:
            if evidence not in existing['provenance']:
                existing['provenance'].append(evidence)
        if not existing['document_url']:
            existing['document_url'] = record['document_url']
    return list(merged.values())


def sort_key(record):
    year = int(record['year']) if record['year'].isdigit() else 0
    return -year, sources.normalize_name(record['name']), record['title']


def rst_text(value):
    return str(value).replace('\\', '\\\\').replace('*', '\\*').replace('`', '\\`')


def personal_site_details():
    """Read facts and explicit URLs from the personal site's generated pages.

    Match the exact canonical YAML source, not a guessed name or URL slug.
    The resulting links are stored in the portable index for other checkouts.
    """
    data_path = PERSONAL_SITE_DIR / 'data/students.json'
    pages_dir = PERSONAL_SITE_DIR / 'portal_content/generated/students'
    if not data_path.is_file() or not pages_dir.is_dir():
        return {}
    records = json.loads(data_path.read_text(encoding='utf-8'))
    page_metadata = {}
    for path in pages_dir.rglob('*.md'):
        if re.search(r' \d+$', path.stem):
            continue
        source = path.read_text(encoding='utf-8')
        metadata = dict(re.findall(r'^([a-z_]+):[ \t]*(.+)$', source, re.M))
        if metadata.get('student_slug') and metadata.get('url'):
            address = urljoin(PERSONAL_SITE_URL, metadata['url'].strip())
            if address.startswith(PERSONAL_SITE_URL):
                metadata['personal_site_url'] = address
                page_metadata[metadata['student_slug'].strip()] = metadata
    details = {}
    for record in records:
        metadata = page_metadata.get(record.get('slug'))
        if not metadata or not record.get('source_file'):
            continue
        pdf = urljoin(PERSONAL_SITE_URL, metadata['student_pdf_url']) if metadata.get('student_pdf_url') else ''
        details['academicDB/' + record['source_file']] = {
            'personal_site_url': metadata['personal_site_url'],
            'personal_pdf_url': pdf if pdf.startswith(PERSONAL_SITE_URL) else '',
            'abstract': str(record.get('abstract') or ''),
            'recorded_date': metadata.get('student_date_label', ''),
            'pages': str(record.get('pages') or ''),
            'personal_institution': metadata.get('student_institution', ''),
            'personal_supervision_note': metadata.get('student_note', ''),
        }
    return details


def preserved_academic_content(source):
    """Keep authored works, PDFs, coauthor blocks and reference definitions."""
    starts = []
    marker = source.find(sources.STUDENT_ARTICLES_START)
    if marker >= 0:
        starts.append(marker)
    headings = re.finditer(
        r'^\*\*(?:TCC / Bachelor.s thesis|[MD]\.Sc\. (?:thesis|dissertation)|'
        r'Ph\.D\. thesis|IC/TCC project|Undergraduate scientific research \(IC\))\*\*:',
        source, re.M | re.I)
    starts.extend(match.start() for match in headings)
    references = source.find('.. Place your references here')
    if references >= 0:
        starts.append(references)
    return source[min(starts):].strip() if starts else ''


def academic_work_is_present(work, content):
    if work.get('document_url') and work['document_url'] in content:
        return True
    title = sources.normalize_name(work['title'])
    return bool(title and title in sources.normalize_name(content))


def render_academic_record(name, slug, works, advisor_slugs, source=''):
    """A neutral, hidden work record; never infer a laboratory affiliation."""
    works = sorted(works, key=sort_key)
    latest = works[0]
    retained = preserved_academic_content(source)
    date_value = metadata_value(source, 'date', date.today().isoformat())
    advisor_refs = ['`Prof. {} </person/{}/>`_'.format(ADVISORS[key][0], key)
                    for key in sorted(advisor_slugs)]
    school = compact(latest['school'])
    lines = [
        name, '_' * max(20, len(name)), '',
        ':date: ' + date_value,
        ':slug: person/' + slug,
        ':status: hidden',
        ':template: academic-record',
        ':profile_kind: academic-record',
        ':profile_registration: record', '',
        '.. Academic supervision record; not a laboratory member profile.', '',
        '**academic info**:', '',
        ' - ' + rst_text(WORK_LABELS[latest['category']]) +
        (', ' + rst_text(school) if school else ''),
        ' - Status: ' + ('In progress' if latest['status'] == 'current' else 'Completed'),
        ' - Year: ' + latest['year'],
        ' - Advisor' + ('s' if len(advisor_refs) > 1 else '') + ': ' + ' and '.join(advisor_refs), '',
    ]
    for work in works:
        if academic_work_is_present(work, retained):
            continue
        heading = "TCC / Bachelor's thesis" if work['category'] == 'tcc' else WORK_LABELS[work['category']]
        title = rst_text(work['title'])
        if work.get('document_url'):
            title = '`{} <{}>`_'.format(title, work['document_url'])
        else:
            title = '*' + title + '*'
        details = [title]
        if work['school']:
            details.append(rst_text(work['school']))
        if work['year']:
            details.append(work['year'])
        lines.extend(['**' + heading + '**:', '', ' - ' + ', '.join(details), ''])

    source_links = {}
    for work in works:
        if work.get('personal_site_url'):
            source_links[work['personal_site_url']] = '{} — {}'.format(
                WORK_LABELS[work['category']], work['year'])
    if source_links:
        lines.extend(['**Academic record sources**:', ''])
        for url, title in source_links.items():
            lines.append(' - `{} <{}>`_'.format(rst_text(title), url))
        lines.append('')
    if retained:
        lines.extend([retained, ''])
    else:
        lines.extend(['.. Place your references here', ''])
    return '\n'.join(lines)


def render_missing_profile(name, slug, works, advisor_slugs):
    if any(work['category'] in {'ic', 'tcc'} for work in works):
        return render_academic_record(name, slug, works, advisor_slugs)
    return render_missing_graduate_profile(name, slug, works, advisor_slugs)


def render_missing_graduate_profile(name, slug, works, advisor_slugs):
    """Render only facts documented by the source records; invent no biography."""
    today = date.today().isoformat()
    works = sorted(works, key=sort_key)
    latest = works[0]
    advisor_refs = ['`Prof. {} </person/{}>`_'.format(ADVISORS[key][0], key)
                    for key in sorted(advisor_slugs)]
    description = '{} completed {} at {} in {}.'.format(
        rst_text(name),
        "a bachelor's final project (TCC)" if latest['category'] == 'tcc'
        else 'a ' + WORK_LABELS[latest['category']],
        rst_text(latest['school']), latest['year'])
    lines = [
        name, '_' * max(20, len(name)), '',
        ':date: ' + today,
        ':slug: person/' + slug, '',
        '.. Profile created from documented academic work; edit freely.', '',
        '.. image:: {static}/images/person/generic.jpg',
        '   :alt: Portrait placeholder for ' + name,
        '   :width: 25%',
        '   :align: left', '',
        description, '',
        '**academic info**:', '',
        ' - ' + rst_text(WORK_LABELS[latest['category']]) + ', ' + rst_text(latest['school']),
        ' - Year: ' + latest['year'],
        ' - Advisor' + ('s' if len(advisor_refs) > 1 else '') + ': ' + ' and '.join(advisor_refs),
        '',
    ]
    for work in works:
        heading = "TCC / Bachelor's thesis" if work['category'] == 'tcc' else WORK_LABELS[work['category']]
        title = rst_text(work['title'])
        if work['document_url']:
            title = '`{} <{}>`_'.format(title, work['document_url'])
        else:
            title = '*' + title + '*'
        lines.extend(['**' + heading + '**:', '',
                      ' - {}, {}, {}'.format(title, rst_text(work['school']), work['year']), ''])
    lines.extend(['.. Place your references here', ''])
    return '\n'.join(lines)


def update_profile_advising():
    """Update the committed index and keep unregistered IC/TCC records hidden.

    Preserve editorial profiles and all documented academic content when
    migrating older automatic undergraduate profiles. Return counts and slugs.
    If AcademicDB is temporarily unavailable,
    keep the committed index intact rather than replacing it with partial data.
    """
    if not sources.ACADEMIC_SOURCES_DIR.is_dir():
        if INDEX_PATH.is_file():
            return {'skipped': True, 'reason': 'AcademicDB unavailable; retained existing supervision index', 'created': []}
        raise FileNotFoundError('AcademicDB is unavailable and no supervision index exists.')

    previous = json.loads(INDEX_PATH.read_text(encoding='utf-8')) if INDEX_PATH.is_file() else {}
    enrichment_fields = ('personal_site_url', 'personal_pdf_url', 'abstract',
                         'recorded_date', 'pages', 'personal_institution',
                         'personal_supervision_note')
    prior_details = {
        record_key(record): {key: record.get(key, '') for key in enrichment_fields}
        for advisor in previous.get('advisors', {}).values()
        for group in advisor.get('groups', [])
        for record in group.get('records', [])
    }
    personal_details = personal_site_details()
    academic = academic_records()
    theses = thesis_records()
    combined = {slug: academic[slug] + theses[slug] for slug in ADVISORS}
    assign_slugs([record for records in combined.values() for record in records])
    published = existing_document_urls([record for records in combined.values() for record in records])
    for records in combined.values():
        for record in records:
            category = 'ic' if record['category'] == 'tcc' else record['category']
            if record['status'] == 'alumni' and record['category'] != 'ic' and not record['document_url']:
                record['document_url'] = verified_document_url(published.get(record['slug'], {}).get(category, ''))
    combined = {slug: merge_records(records) for slug, records in combined.items()}
    for records in combined.values():
        for record in records:
            details = next((personal_details[evidence['source']]
                            for evidence in record['provenance']
                            if evidence['source'] in personal_details),
                           prior_details.get(record_key(record), {}))
            for key in enrichment_fields:
                record[key] = details.get(key, '')

    payload = {'schema_version': 2, 'advisors': {}}
    by_person = defaultdict(list)
    person_advisors = defaultdict(set)
    for advisor_slug, records in combined.items():
        groups = []
        for status, category, label in GROUPS:
            members = sorted((record for record in records
                              if record['status'] == status and record['category'] == category), key=sort_key)
            if members:
                groups.append({'id': status + '-' + category, 'label': label,
                               'status': status, 'category': category, 'records': members})
        payload['advisors'][advisor_slug] = {'name': ADVISORS[advisor_slug][0], 'groups': groups}
        for record in records:
            by_person[record['slug']].append(record)
            person_advisors[record['slug']].add(advisor_slug)

    created = []
    migrated = []
    for slug, works in sorted(by_person.items()):
        path = PERSON_DIR / (slug + '.rst')
        source = path.read_text(encoding='utf-8') if path.is_file() else ''
        unique_works = merge_records(works)
        undergraduate = any(work['category'] in {'ic', 'tcc'} for work in unique_works)
        if path.exists():
            if undergraduate and not is_registered_profile(source) and not is_academic_record(source):
                source = render_academic_record(unique_works[0]['name'], slug, unique_works,
                                                person_advisors[slug], source=source)
                path.write_text(source, encoding='utf-8')
                migrated.append(slug)
        elif any(can_generate_student_page(work) for work in unique_works):
            source = render_missing_profile(unique_works[0]['name'], slug, unique_works, person_advisors[slug])
            path.write_text(source, encoding='utf-8')
            created.append(slug)
        for record in works:
            record['profile_registered'] = is_registered_profile(source)
            record['profile_kind'] = ('none' if not source else
                                      'academic-record' if is_academic_record(source) else 'profile')
    encoded = json.dumps(payload, ensure_ascii=False, indent=2) + '\n'
    changed = not INDEX_PATH.is_file() or INDEX_PATH.read_text(encoding='utf-8') != encoded
    if changed:
        INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
        INDEX_PATH.write_text(encoded, encoding='utf-8')
    return {'skipped': False, 'changed': changed, 'created': created, 'migrated': migrated,
            'people': {slug: len({record['slug'] for record in records}) for slug, records in combined.items()},
            'records': {slug: len(records) for slug, records in combined.items()}}


if __name__ == '__main__':
    print(json.dumps(update_profile_advising(), ensure_ascii=False, indent=2))
