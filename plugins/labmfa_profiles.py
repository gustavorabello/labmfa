"""Render every person with the shared profile layout, leaving RST sources intact."""

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from pelican import signals
from pelican.contents import Page
from profile_policy import can_link_supervision
from scripts.mosaic_images import update_mosaic

try:
    from PIL import Image, ImageOps
except ImportError:  # Without Pillow, students appear with monograms.
    Image = None


# Candidate themes, matched against each work's title, abstract and author
# keywords (English and Portuguese). A profile shows the themes that recur most.
KEYWORDS = [
    ('Finite elements', r'finite[ -]*elements?|\bfem\b|\bfea\b|\bale-fe\b|elementos? finitos?'),
    ('Multiphase flows', r'multi[ -]?phase|two[ -]*phase|multifasic|bifasic'),
    ('ALE methods', r'\bale\b|arbitrary lagrangian[ -]*eulerian|lagrangian[oa]? euleriano arbitrario'),
    ('Semi-Lagrangian', r'semi[ -]*lagrang'),
    ('Surface tension', r'surface tension|tensao superficial|capillar'),
    ('Bubbles & drops', r'bubbl|droplet|\bdrops\b(?<!pressure drops)|\bbolhas?\b|\bgotas?\b'),
    ('Heat transfer', r'heat transfer|heat flux|\bheated\b|\bheat\b|(?<!iso)thermal|transferencia de calor|calor\b|termic'),
    ('Thermal radiation', r'radiati|radiacao|radiant'),
    ('Mass transfer', r'mass transfer|transferencia de massa|species transport|diffusion[ -]reaction'),
    ('Phase change', r'phase[ -]change|boiling|evaporat|condensat|mudanca de fase|ebulicao'),
    ('Fluid–structure', r'fluid[ -]*(?:structure|solid)|fluido[ -]estrutura|\bfsi\b|(?:flow|vortex)[ -]induced vibration'),
    ('Unstructured meshes', r'unstructured (?:mesh|grid)|malhas? nao[ -]estruturadas?'),
    ('Periodic boundaries', r'periodic boundar|condic\w* de contorno periodica'),
    ('Moving meshes', r'moving mesh|remesh|adaptive mesh|mesh (?:motion|adaptation|refinement)|malhas? move'),
    ('Porous media', r'porous|darcy|forchheimer|meios? porosos?'),
    ('Blood flow', r'blood|hemodynamic|hemodinamic|\bstents?\b|\barter(?:y|ies|ial)\b|\bsangu'),
    ('Biofuels', r'biofuel|biodiesel|biocombust|transesterif'),
    ('Microreactors', r'micro[ -]*reactor|microrreator'),
    ('Microchannels', r'micro[ -]*channel|microcana'),
    ('Electrochemistry', r'electrochem|eletroquim|electrode|eletrodo|corrosion|corrosao'),
    ('Rotating-disk flow', r'rotating[ -]dis[ck]|disco rotat'),
    ('Coalescence', r'coalesc'),
    ('Front tracking', r'front[ -]*tracking'),
    ('Level set', r'level[ -]set'),
    ('Curvature', r'curvature|laplace[ -]*beltrami|curvatura'),
    ('Non-Newtonian fluids', r'non[ -]newtonian|nao[ -]newtonian|viscoelastic|shear[ -]thinning|carreau'),
    ('Navier–Stokes', r'navier[ -]*stokes'),
    ('Vorticity formulation', r'stream[ -]?function|vorticity formulation|funcao corrente'),
    ('Projection method', r'projection method|metodo da projecao|fractional[ -]step'),
    ('Convection–diffusion', r'convection[ -]diffusion|advection[ -]diffusion|conveccao[ -]difusao'),
    ('Natural convection', r'natural convection|free convection|buoyan|boussinesq|conveccao natural'),
    ('CFD', r'\bcfd\b|computational fluid dynamics|fluidodinamica computacional|dinamica dos fluidos computacional'),
    ('Aerodynamics', r'aerodynamic|airfoil|aerofoil|aerodinam|aerofolio|\bwings?\b'),
    ('Boundary layers', r'boundary[ -]layers?|camadas? limites?'),
    ('Wind tunnel', r'wind[ -]tunnel|tunel de vento'),
    ('Wind energy', r'wind (?:energy|turbines?|power|farms?)|eolic|aerogerador'),
    ('Compressible flows', r'(?<!in)(?<!in-)compressib|(?<!in)compressive|shock wave|onda de choque|supersonic|transonic|gas dynamics|dinamica dos gases'),
    ('Hydrodynamic stability', r'hydrodynamic (?:stability|instabilit)|stability analysis|linear stability|estabilidade hidrodinamica|instabilidades? hidrodinamica'),
    ('Pipes & risers', r'pipelines?|pipe flow|\bpipes?\b|\brisers?\b|tubulac|\bdutos?\b'),
    ('Offshore engineering', r'offshore|subsea|submarine|mooring|marine'),
    ('Vortex dynamics', r'vortex|vortices\b|vortice\b|vortical'),
    ('Turbulence', r'turbulen|large[ -]eddy|\brans\b'),
    ('Optimization', r'optimi[sz]|otimiza'),
    ('Indoor airflow', r'indoor|ventilation|\bhvac\b|climatiza|acclimati'),
    ('Electronics cooling', r'electronics? cooling|thermal management|heat sinks?|arrefecimento'),
]


STUDENT_LEVELS = {'postdoc': 'Postdoc', 'phd': 'D.Sc.', 'msc': 'M.Sc.', 'ic': 'IC', 'tcc': 'TCC'}
TCC_SCROLL_THRESHOLD = 8
NAME_PARTICLES = {'da', 'das', 'de', 'do', 'dos', 'e'}
PERSON_PHOTO = re.compile(r'^\.\. (?:image|figure):: *\{static\}/?(images/person/\S+)', re.M)
# Small photos are cropped from the profile photos at build time, at two to three times their display size:
# round supervision avatars (22-34px) and the 56x70 portraits of the students page.
AVATAR_DIR = 'images/person/avatars'
AVATAR_SIZE = (72, 72)
PORTRAIT_DIR = 'images/person/portraits'
PORTRAIT_SIZE = (120, 150)
# Staff page: card labels for the hand-written sections, matched on their headings.
STAFF_ROLES = [
    (r'head', 'Head of the laboratory'),
    (r'admin', 'Administrative staff'),
    (r'techn', 'Technical staff'),
    (r'post-?doc', 'Postdoc'),
]
COLLABORATORS = re.compile(r'collaborat', re.I)
# Students page: current researchers by level, then alumni by year of their latest work.
STUDENT_DIRECTORY_LEVELS = [
    ('postdoc', 'Postdoctoral researchers'),
    ('phd', 'D.Sc. candidates'),
    ('msc', 'M.Sc. students'),
    ('ic', 'Undergraduate research (IC)'),
]

# Card labels for the chronological view, where the type headings are gone.
PUBLICATION_KINDS = {
    'journal-publications': 'Journal',
    'conference-publications': 'Conference',
    'abstract-publications': 'Abstract',
    'book-publications': 'Book',
    'chapter-publications': 'Chapter',
}


def normalized(value):
    value = unicodedata.normalize('NFKD', str(value)).lower()
    return ''.join(c for c in value if not unicodedata.combining(c)).replace('–', '-').replace('—', '-')


def plain(node):
    return ' '.join(node.get_text(' ', strip=True).split())


def label(node):
    return normalized(plain(node)).rstrip(' :')


def add_class(node, value):
    node['class'] = list(dict.fromkeys(node.get('class', []) + value.split()))
    return node


def title_key(value):
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', normalized(value)).split())


@lru_cache(maxsize=2)
def advising_data(path, modified):
    return json.loads(Path(path).read_text(encoding='utf-8')).get('advisors', {})


def person_photo(content_path, slug):
    """Return a person's own photo, relative to the content directory, or None for the placeholder."""
    source = Path(content_path) / 'pages/person' / (slug + '.rst')
    match = PERSON_PHOTO.search(source.read_text(encoding='utf-8')) if source.is_file() else None
    if not match or Path(match.group(1)).stem == 'generic' or not (Path(content_path) / match.group(1)).is_file():
        return None
    return match.group(1)


def avatar_path(photo):
    return AVATAR_DIR + '/' + Path(photo).stem + '.jpg'


def portrait_path(photo):
    return PORTRAIT_DIR + '/' + Path(photo).stem + '.jpg'


def monogram(name):
    # Skip particles and abbreviations, including titles such as Prof. and M.Sc.
    words = [word for word in name.split() if word.lower() not in NAME_PARTICLES and not word.endswith('.')]
    return (words[0][0] + (words[-1][0] if len(words) > 1 else '')).upper() if words else ''


def crop_photo(source_path, target, size):
    """Save a small copy of a photo at the given size and aspect ratio."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source_path) as source:
        source.draft('RGB', (size[0] * 2, size[1] * 2))
        image = ImageOps.exif_transpose(source)
        if 'A' in image.getbands() or 'transparency' in image.info:
            # JPEG has no transparency: lay cut-out photos on white.
            image = Image.alpha_composite(Image.new('RGBA', image.size, 'white'), image.convert('RGBA'))
        image = image.convert('RGB')
    ratio = size[0] / size[1]
    width = min(image.width, round(image.height * ratio))
    height = round(width / ratio)
    # Keep the face: the profile photo is framed at 35% from the top as well.
    left, top = (image.width - width) // 2, round((image.height - height) * 0.35)
    image = image.crop((left, top, left + width, top + height)).resize(size, Image.LANCZOS)
    image.save(target, 'JPEG', quality=82, optimize=True, progressive=True)


def write_person_images(pelican):
    """Crop an avatar and a portrait for every person whose profile has a photo."""
    content = Path(pelican.settings['PATH'])
    if Image is None:
        return
    slugs = {path.stem for path in (content / 'pages/person').glob('*.rst')}
    for photo in sorted({person_photo(content, slug) for slug in slugs} - {None}):
        crop_photo(content / photo, Path(pelican.output_path) / avatar_path(photo), AVATAR_SIZE)
        crop_photo(content / photo, Path(pelican.output_path) / portrait_path(photo), PORTRAIT_SIZE)


@lru_cache(maxsize=2)
def publication_texts(path, modified):
    """Index the committed abstracts and author keywords by DOI and by title."""
    by_doi, by_title = {}, {}
    for record in json.loads(Path(path).read_text(encoding='utf-8')).get('publications', []):
        if record.get('doi'):
            by_doi.setdefault(record['doi'], record)
        # The same title can recur at different events; keep every edition.
        by_title.setdefault(title_key(record['title']), []).append(record)
    return by_doi, by_title


@lru_cache(maxsize=2)
def supervised_work_texts(path, modified):
    """Index thesis and project abstracts from the supervision records."""
    works = {}
    for advisor in advising_data(path, modified).values():
        for group in advisor.get('groups', []):
            for record in group['records']:
                key = title_key(record.get('title', ''))
                if key and (key not in works or record.get('abstract') and not works[key].get('abstract')):
                    works[key] = record
    return works


class Markup:
    """Build page fragments with the soup of the page being rewritten."""

    def __init__(self, page):
        self.page = page
        self.soup = BeautifulSoup(page._content, 'html.parser')

    def node(self, name, content=None, cls=None, **attrs):
        node = self.soup.new_tag(name, attrs=attrs)
        if cls:
            node['class'] = cls.split()
        if content is not None:
            for child in content if isinstance(content, (list, tuple)) else [content]:
                node.append(child)
        return node

    def person_image(self, slug, name, cls, path, size):
        """Return the person's cropped photo, or their initials when there is none."""
        photo = person_photo(self.page.settings['PATH'], slug) if Image is not None else None
        if not photo:
            return self.node('span', monogram(name), cls, **{'aria-hidden': 'true'})
        return self.node('img', None, cls, src='/' + path(photo), alt='', width=str(size[0]), height=str(size[1]),
                         loading='lazy', decoding='async')


class ProfileRenderer(Markup):
    def __init__(self, page):
        super().__init__(page)
        self.slug = page.slug.rsplit('/', 1)[-1]
        self.prefix = 'profile-' + self.slug
        self.records = []
        self.record_only = getattr(page, 'profile_kind', '') == 'academic-record'
        self.academic_sources = []
        self.used_abstracts = set()
        self.texts_by_doi, self.texts_by_title, self.work_texts = {}, {}, {}
        source_index = Path(page.settings['PATH']) / 'data/person-advising.json'
        if source_index.is_file():
            index_args = (str(source_index.resolve()), source_index.stat().st_mtime_ns)
            self.work_texts = supervised_work_texts(*index_args)
            if self.record_only:
                self.academic_sources = [
                    record for advisor in advising_data(*index_args).values() for group in advisor.get('groups', [])
                    for record in group['records'] if record['slug'] == self.slug
                ]
        text_index = Path(page.settings['PATH']) / 'data/publication-text.json'
        if text_index.is_file():
            self.texts_by_doi, self.texts_by_title = publication_texts(
                str(text_index.resolve()), text_index.stat().st_mtime_ns)

    def move_contents(self, node):
        return [child.extract() for child in list(node.contents)]

    def section(self, title, key, children, cls='person-section'):
        return self.node('section', [self.node('h2', title, id=self.prefix + '-' + key), *children], cls,
                         **{'aria-labelledby': self.prefix + '-' + key})

    def clean_source(self):
        for node in self.soup.find_all(string=lambda text: isinstance(text, Comment)):
            node.extract()
        for node in self.soup.select('.line-block'):
            if not plain(node):
                node.decompose()
        for style in self.soup.find_all('style'):
            if re.search(r'\.(prof-author|profile-author)\s*\{', style.get_text()):
                style.decompose()
        for node in self.soup.select('.prof-author, .profile-author'):
            node['class'] = ['person-author']
        for block in self.soup.find_all('blockquote'):
            elements = [n for n in block.contents if isinstance(n, Tag)]
            if elements and all(n.name in {'ul', 'ol'} for n in elements):
                block.unwrap()

    def work_text(self, title_text, title_nodes, year):
        """Return the work's full text: its title, abstract and author keywords."""
        record = None
        link = next((n for n in title_nodes if isinstance(n, Tag) and n.name == 'a' and n.get('href')), None)
        doi = re.search(r'doi\.org/(.+)$', unquote(link['href'])) if link else None
        if doi:
            record = self.texts_by_doi.get(doi.group(1).strip().lower())
        key = title_key(title_text)
        editions = self.texts_by_title.get(key, [])
        record = (record or next((r for r in editions if str(r.get('year')) == year), None)
                  or next(iter(editions), None) or self.work_texts.get(key) or {})
        return normalized(' '.join([title_text, record.get('abstract', ''), ' '.join(record.get('keywords', []))]))

    def work_entry(self, original, academic=False, kind='', tier=''):
        """Rearrange citation fragments without rewriting their text or links."""
        title = original.find(['a', 'strong', 'em'])
        # Author names are spans; the first link/strong is the work title.
        if title and title.parent.name == 'p':
            title.parent.unwrap()
        parts = list(original.contents)
        if title in parts:
            index = parts.index(title)
            before, after = parts[:index], parts[index + 1:]
            title_nodes = [title.extract()]
        else:
            before, after = [], []
            title_nodes = self.move_contents(original)
        title_text = ' '.join(n.get_text(' ', strip=True) if isinstance(n, Tag) else str(n) for n in title_nodes)
        venue_text = ' '.join(n.get_text(' ', strip=True) if isinstance(n, Tag) else str(n) for n in after)
        years = re.findall(r'\b(?:19|20)\d{2}\b', venue_text)
        year = years[-1] if years else ''
        text = self.work_text(title_text, title_nodes, year)
        if after and isinstance(after[0], NavigableString):
            # The citation continues the title sentence; the card starts the venue on its own line.
            trimmed = NavigableString(str(after[0]).lstrip(' .,;'))
            after[0].replace_with(trimmed)
            after[0] = trimmed
        ident = self.prefix + '-work-' + str(len(self.records) + 1)
        self.records.append((ident, text))
        title_node = self.node('p', title_nodes, 'person-worktitle' if academic else 'person-paper-title')
        content = [title_node]
        if before and any(str(n).strip() for n in before):
            content.append(self.node('p', [n.extract() for n in before], 'person-authors'))
        if after:
            content.append(self.node('p', [n.extract() for n in after], 'person-subtext'))
        if academic and self.record_only:
            content.extend(self.work_details(title_text, title_node))
        # The year leads the card in the grouped view; the kind replaces it in the chronological view.
        meta = self.node('p', [self.node('span', kind, 'person-pubkind'), self.node('span', year, 'person-pubyear')],
                         'person-pubmeta', **{'aria-hidden': 'true'})
        return self.node('li', [meta, self.node('div', content, 'person-paper')], 'person-work-entry', id=ident,
                         **{'data-year': year, 'data-tier': tier})

    def work_details(self, title_text, title_node):
        """Attach documented details to the matching work, never to a namesake."""
        title_key = ' '.join(normalized(title_text).split())
        link = title_node.find('a', href=True)
        matches = [record for record in self.academic_sources
                   if ' '.join(normalized(record['title']).split()) == title_key
                   or (link and record.get('document_url') == link['href'])]
        if not matches:
            return []
        record = max(matches, key=lambda item: bool(item.get('abstract')))
        details = []
        meta = []
        if record.get('recorded_date'):
            meta.append('Recorded date: ' + record['recorded_date'])
        if record.get('pages'):
            meta.append(str(record['pages']) + ' pages')
        if meta:
            details.append(self.node('p', ' · '.join(meta), 'person-work-meta'))
        note = record.get('personal_supervision_note') or record.get('supervision_note')
        if note:
            details.append(self.node('p', note, 'person-work-meta'))
        abstract = record.get('abstract', '').strip()
        if abstract and abstract not in self.used_abstracts:
            self.used_abstracts.add(abstract)
            paragraphs = [value.strip() for value in re.split(r'\n\s*\n', abstract) if value.strip()]
            details.append(self.node('div', [self.node('p', value) for value in paragraphs], 'person-work-abstract'))
        if not link and record.get('personal_pdf_url', '').startswith(('https://', 'http://')):
            details.append(self.node('a', 'Document (PDF) ↗', 'person-pdf', href=record['personal_pdf_url']))
        return details

    def publication_group(self, title, key, items, tier, academic=False, kind='Publication'):
        heading = self.node('h3', [title, self.node('span', str(len(items)))], id=key)
        entries = [self.work_entry(item, academic=academic, kind=kind, tier=tier) for item in items]
        return self.node('section', [heading, self.node('ul', entries, 'person-publication-list')],
                         'person-publication-group', **{'data-tier': tier, 'aria-labelledby': key})

    def cloud(self):
        if len(self.records) < 3:
            return None
        topics = []
        # On longer bibliographies a theme must recur to earn a place in the cloud.
        minimum = 2 if len(self.records) >= 8 else 1
        for name, pattern in KEYWORDS:
            matches = [ident for ident, text in self.records if re.search(pattern, text)]
            if len(matches) >= minimum:
                topics.append((name, matches))
        topics.sort(key=lambda item: (-len(item[1]), item[0]))
        topics = topics[:14]
        if not topics:
            return None
        maximum = len(topics[0][1])
        order = [4, 0, 7, 2, 9, 5, 1, 11, 6, 3, 10, 8, 12, 13]
        shifts = [4, -3, 5, 0, -4, 3, -2, 5, -4, 2, -1, 4, -3, 1]
        words = []
        for position, index in enumerate(i for i in order if i < len(topics)):
            name, matches = topics[index]
            count = len(matches)
            words.append(self.node('button', name, 'person-keyword', type='button', **{
                'data-topic': re.sub(r'[^a-z0-9]+', '-', normalized(name)).strip('-'),
                'data-matches': ' '.join(matches),
                'data-emphasis': 'primary' if index < 3 else 'secondary',
                'data-tooltip': '{} {}'.format(count, 'reference' if count == 1 else 'references'),
                'aria-label': '{}: list {} references by year'.format(name, count),
                'aria-pressed': 'false',
                'aria-controls': self.prefix + '-results ' + self.prefix + '-timeline',
                'style': '--keyword-size:{:.2f}px;--keyword-mobile-size:{:.2f}px;--keyword-shift:{}px'.format(
                    12 + 18 * count / maximum, 11 + 15 * count / maximum, shifts[position]),
            }))
        return self.node('div', [
            self.node('div', words, 'person-keyword-cloud', role='group', **{'aria-label': 'Filter publications by research theme'}),
            self.node('div', [
                self.node('button', 'All publications', 'person-filter-reset', type='button', **{
                    'aria-pressed': 'true', 'aria-controls': self.prefix + '-results ' + self.prefix + '-timeline'}),
                self.node('span', '{} references'.format(len(self.records)), 'person-filter-status', role='status',
                          **{'aria-live': 'polite', 'aria-atomic': 'true'})
            ], 'person-filter-summary')
        ], 'person-keyword-filter')

    def students(self):
        path = Path(self.page.settings['PATH']) / 'data/person-advising.json'
        if not path.exists():
            return None
        advisor = advising_data(str(path.resolve()), path.stat().st_mtime_ns).get(self.slug)
        if not advisor:
            return None
        levels = {'current': [], 'alumni': []}
        people = {'current': set(), 'alumni': set()}
        # Name rows plus a heading line per level; used to give the longer panel more width.
        weights = {'current': 0, 'alumni': 0}
        for group in advisor.get('groups', []):
            status = 'alumni' if group.get('status') == 'alumni' else 'current'
            category = group.get('category')
            # The alumni history includes completed work even without a profile.
            by_slug = {}
            for record in group['records']:
                if status == 'current':
                    if record.get('profile_kind') == 'academic-record':
                        continue
                    if category in {'ic', 'tcc'} and not record.get('profile_registered'):
                        continue
                by_slug.setdefault(record['slug'], []).append(record)
            if not by_slug:
                continue
            items = [self.student_item(slug, records) for slug, records in by_slug.items()]
            heading = self.node('h4', [STUDENT_LEVELS.get(category, group['label']),
                                      self.node('span', str(len(items)))], title=group['label'])
            names = self.node('ul', items, 'person-student-names')
            weight = len(items)
            if category == 'tcc' and len(items) > TCC_SCROLL_THRESHOLD:
                weight = TCC_SCROLL_THRESHOLD
                add_class(names, 'person-student-scroll')
                names['tabindex'] = '0'
                names['aria-label'] = group['label']
                heading.append(self.node('span', 'Scroll ↕', 'person-student-hint', **{'aria-hidden': 'true'}))
            levels[status].append(self.node('div', [heading, names], 'person-student-level'))
            people[status].update(by_slug)
            weights[status] += weight + 2
        blocks = []
        for status, title, note in [('current', 'Active', 'Year of entry'), ('alumni', 'Alumni', 'Year of completion')]:
            if levels[status]:
                key = self.prefix + '-students-' + status
                blocks.append(self.node('section', [
                    self.node('h3', [title, self.node('span', str(len(people[status])), 'person-student-count')], id=key),
                    self.node('p', note, 'person-student-note'),
                    *levels[status]
                ], 'person-student-block', **{'aria-labelledby': key, 'data-status': status}))
        if not blocks:
            return None
        attrs = {}
        if len(blocks) == 2:
            share = min(max(weights['current'] / sum(weights.values()), .36), .64)
            attrs['style'] = '--student-columns:minmax(0,{:.2f}fr) minmax(0,{:.2f}fr)'.format(share, 1 - share)
        return self.section('Students & supervision', 'students', [self.node('div', blocks, 'person-student-blocks', **attrs)],
                            'person-section person-students')

    def student_item(self, slug, records):
        name = records[0]['name']
        path = Path(self.page.settings['PATH']) / 'pages/person' / (slug + '.rst')
        source = path.read_text(encoding='utf-8') if path.is_file() else ''
        avatar = self.person_image(slug, name, 'person-student-avatar', avatar_path, (22, 22))
        parts = [avatar, self.node('span', name, 'person-student-name')]
        years = sorted({str(r['year']) for r in records if r.get('year')}, reverse=True)
        if years:
            parts.append(self.node('span', ', '.join(years), 'person-student-meta'))
        if any(r.get('role') == 'coadvisor' for r in records):
            parts.append(self.node('span', ['co', self.node('span', '-supervision', 'person-visually-hidden')],
                                   'person-student-co', title='Co-supervision'))
        if not can_link_supervision(source, records):
            return self.node('li', self.node('span', parts, 'person-student'))
        link = self.node('a', parts, 'person-student', href='/person/' + slug + '/')
        if records[0].get('profile_kind') == 'academic-record':
            link['title'] = 'Academic supervision record'
        return self.node('li', link)

    def render(self):
        self.clean_source()
        photo = self.soup.find('img')
        if photo:
            photo.extract()
            photo.attrs.pop('style', None)
            photo.attrs.pop('width', None)
            add_class(photo, 'person-photo')
        academic, interests, qualifications, works = [], [], [], []
        pub_intro = []
        for paragraph in list(self.soup.find_all('p', recursive=False)):
            key = label(paragraph)
            following = paragraph.find_next_sibling()
            target = None
            if key in {'academic info', 'professional info'}:
                target = academic
            elif key == 'research interests':
                target = interests
            elif key == 'professional qualification':
                target = qualifications
            elif re.fullmatch(r'(?:[md]\.sc\. (?:thesis|dissertation)|ph\.d\. thesis|ic/tcc project|tcc / bachelor.s thesis|undergraduate scientific research \(ic\))', key):
                if following and following.name in {'ul', 'ol'}:
                    works.append((key, [li.extract() for li in following.find_all('li', recursive=False)]))
                    following.decompose()
                    paragraph.decompose()
                continue
            elif key.startswith('publications') and paragraph.find('strong'):
                if 'with prof.' in key:
                    # Keep the source's qualification of this bibliography.
                    add_class(paragraph, 'person-subtext')
                    pub_intro.append(paragraph.extract())
                else:
                    paragraph.decompose()
                if following and following.name == 'p' and not following.find('strong', recursive=False):
                    add_class(following, 'person-subtext')
                    pub_intro.append(following.extract())
                continue
            if target is not None and following and following.name in {'ul', 'ol'}:
                target.extend(li.extract() for li in following.find_all('li', recursive=False))
                following.decompose()
                paragraph.decompose()

        # Older profiles have unlabeled academic lists or an inline interests label.
        for ul in list(self.soup.find_all('ul', recursive=False)):
            for li in list(ul.find_all('li', recursive=False)):
                strong = li.find('strong')
                if strong and label(strong) == 'research interests':
                    strong.decompose()
                    if li.contents and isinstance(li.contents[0], NavigableString):
                        li.contents[0].replace_with(str(li.contents[0]).lstrip(' :'))
                    interests.append(li.extract())
            if not academic and re.search(r'CV:|e-mail|ORCID:|home page:', plain(ul), re.I):
                academic.extend(li.extract() for li in ul.find_all('li', recursive=False))
            if not plain(ul):
                ul.decompose()

        groups = []
        for listing in list(self.soup.select('.publications-list')):
            parent = listing.parent
            heading = parent.find(re.compile(r'^h[1-6]$'), recursive=False)
            title = plain(heading) if heading else 'Publications'
            tier = 'journal' if 'journal-publications' in listing.get('class', []) else (
                'book' if any(c in listing.get('class', []) for c in ['book-publications', 'chapter-publications']) else 'other')
            key = parent.get('id', self.prefix + '-' + re.sub(r'[^a-z0-9]+', '-', normalized(title)))
            items = [li.extract() for li in listing.find_all('li', recursive=False)]
            kind = next((PUBLICATION_KINDS[c] for c in listing.get('class', []) if c in PUBLICATION_KINDS), 'Publication')
            groups.append(self.publication_group(title, key, items, tier, kind=kind))
            listing.decompose()
            if heading:
                heading.decompose()
            if not plain(parent):
                parent.decompose()

        graduate, undergraduate = [], []
        for name, items in works:
            (undergraduate if 'tcc' in name or 'bachelor' in name or name == 'undergraduate scientific research (ic)' else graduate).extend(items)
        if self.slug == 'gustavoRabello':
            thesis = self.soup.find('a', href=re.compile(r'infoscience\.epfl\.ch/entities/publication/'))
            if thesis:
                # The biography documents this thesis but does not give its title.
                graduate.append(self.node('li', [
                    self.node('a', 'Ph.D. thesis', href=thesis['href']), ', EPFL, 2012'
                ]))
        if graduate:
            groups.append(self.publication_group('Theses & dissertations', self.prefix + '-theses', graduate, 'thesis', academic=True, kind='Thesis'))
        if undergraduate:
            groups.append(self.publication_group('Undergraduate research & TCC', self.prefix + '-undergraduate-work', undergraduate, 'other', academic=True, kind='IC / TCC'))
        groups.sort(key=lambda group: {'journal': 0, 'thesis': 1, 'book': 2, 'other': 3}[group['data-tier']])

        identity = self.node('div')
        if self.record_only:
            identity.append(self.node('p', 'Academic supervision record', 'person-role'))
        elif academic:
            role = re.split(r' at |,\s*', plain(academic[0]), maxsplit=1)[0]
            identity.append(self.node('p', role, 'person-role'))
        identity.append(self.node('h1', BeautifulSoup(str(self.page.title), 'html.parser').get_text(), id=self.page.slug))
        affiliation, links, contact, project = [], [], [], []
        for item in academic:
            key = label(item)
            if re.match(r'(e-?mail|mail\s*|phone)\s*:', key):
                target = contact
            elif re.match(r'(cv|orcid|home page|linkedin)\s*:', key):
                target = links
            elif re.match(r'(project|year|advisors?|co-advisors?)\s*:', key):
                target = project
            else:
                target = affiliation
            target.append(self.node('p', self.move_contents(item)))
        for items, cls in [(affiliation, 'person-affiliation'), (links, 'person-links'), (contact, 'person-contact-inline')]:
            if items:
                identity.append(self.node('div', items, cls))
        header = self.node('header', ([photo] if photo else []) + [identity],
                           'person-heading' + ('' if photo else ' person-heading-without-photo'))

        bio = [n.extract() for n in list(self.soup.contents) if isinstance(n, Tag) or str(n).strip()]
        sections = []
        extra_bio = []
        if self.slug == 'gustavoRabello' and len(bio) >= 8:
            # Keep the approved compact opening; every original paragraph remains.
            extra_bio = [self.section('Numerical methods & software', 'methods', bio[2:5], 'person-section person-prose'),
                         self.section('Academic trajectory', 'trajectory', bio[5:], 'person-section person-prose')]
            bio = bio[:2]
        sidebar = []
        if interests:
            sidebar.append(self.section('Research interests', 'interests', [self.node('ul', interests, 'person-interests')], 'person-priority-interests'))
        if project:
            sidebar.append(self.node('div', project, 'person-project'))
        if bio or sidebar:
            first = []
            if bio:
                first.append(self.section('Academic record' if self.record_only else ('Research overview' if interests else 'Profile'), 'overview', bio, 'person-section person-prose'))
            if sidebar:
                first.append(self.node('aside', sidebar, 'person-research-sidebar', **{'aria-label': 'Research information'}))
            sections.append(self.node('div', first, 'person-first-screen' + ('' if bio and sidebar else ' person-first-screen-without-sidebar')))
        sections.extend(extra_bio)
        if qualifications:
            sections.append(self.section('Professional qualification', 'qualifications', [self.node('ul', qualifications, 'person-qualifications')]))

        students = None if self.record_only else self.students()
        if groups:
            pubs = self.section('Publications & academic work', 'publications', pub_intro, 'person-pubs')
            cloud = None if self.record_only else self.cloud()
            if cloud:
                pubs.append(cloud)
            pubs.append(self.node('nav', [self.node('a', str(g.h3.contents[0]), href='#' + g.h3['id']) for g in groups],
                                  'person-jump-links', **{'aria-label': 'Publication sections'}))
            pubs.append(self.node('div', groups, 'person-filter-results', id=self.prefix + '-results'))
            if cloud:
                # Filled with the matching works, newest first, when a theme is selected.
                pubs.append(self.node('div', None, 'person-timeline', id=self.prefix + '-timeline', hidden=''))
            sections.append(pubs)
        if students:
            sections.append(students)
        nav_items = []
        if bio:
            nav_items.append(('Overview', 'overview'))
        if students:
            nav_items.append(('Students & supervision', 'students'))
        if groups:
            nav_items.append(('Publications & academic work', 'publications'))
        navigation = self.node('nav', [self.node('a', title, href='#' + self.prefix + '-' + key) for title, key in nav_items],
                               'person-section-nav', **{'aria-label': 'Profile sections'})
        return '\n'.join(str(n) for n in [header, navigation, *sections])


class StudentsDirectory(Markup):
    """Lay out the students page from the committed roster: portrait cards, then an alumni timeline."""

    def __init__(self, page, roster):
        super().__init__(page)
        self.current = roster.get('current', [])
        self.alumni = roster.get('alumni', [])

    def card(self, record):
        level = STUDENT_LEVELS.get(record['category'], record['category'])
        return self.node('li', self.node('a', [
            self.person_image(record['slug'], record['name'], 'directory-portrait', portrait_path, (56, 70)),
            self.node('span', [
                self.node('span', record['name'], 'directory-name'),
                self.node('span', '{} · since {}'.format(level, record['year']) if record['year'] else level, 'directory-meta'),
                self.node('span', record['title'], 'directory-project'),
            ], 'directory-card-body'),
        ], 'directory-card', href='/person/' + record['slug'] + '/'))

    def alum(self, slug, records):
        # One line per distinct work; a work recorded in several years shows its span.
        works = {}
        for record in records:
            works.setdefault((record['category'], record['title']), []).append(record['year'])
        lines = []
        for (category, title), years in works.items():
            years = sorted({year for year in years if year})
            span = years[0] + ('–' + years[-1] if len(years) > 1 else '') if years else ''
            lines.append(self.node('li', [
                self.node('span', ' '.join(filter(None, [STUDENT_LEVELS.get(category, category), span])), 'directory-chip'),
                self.node('span', title, 'directory-work'),
            ]))
        name = records[0]['name']
        return self.node('li', [
            self.person_image(slug, name, 'directory-avatar', avatar_path, (34, 34)),
            self.node('div', [self.node('a', name, 'directory-name', href='/person/' + slug + '/'),
                              self.node('ul', lines, 'directory-works')]),
        ], 'directory-alum')

    def render(self):
        lead = [add_class(paragraph.extract(), 'directory-lead') for paragraph in self.soup.select('.directory-lead')]
        people = {}
        for record in self.alumni:
            people.setdefault(record['slug'], []).append(record)
        stats, levels = [], []
        for category, title in STUDENT_DIRECTORY_LEVELS:
            records = [record for record in self.current if record['category'] == category]
            if not records:
                continue
            stats.append(self.node('div', [self.node('dt', STUDENT_LEVELS[category]), self.node('dd', str(len(records)))]))
            levels.append(self.node('div', [
                self.node('h3', [title, ' ', self.node('span', str(len(records)))]),
                self.node('ul', [self.card(record) for record in records], 'directory-cards'),
            ], 'directory-level'))
        if people:
            stats.append(self.node('div', [self.node('dt', 'Alumni'), self.node('dd', str(len(people)))], 'directory-stat-alumni'))
        sections = [*lead, self.node('dl', stats, 'directory-stats')]
        if levels:
            sections.append(self.node('section', [
                self.node('h2', ['Current researchers ', self.node('span', str(len(self.current)))], id='students-current'),
                *levels,
            ], 'directory-section', **{'aria-labelledby': 'students-current'}))
        by_year = {}
        for slug, records in people.items():
            # Records arrive newest first, so the first year places the person on the timeline.
            by_year.setdefault(records[0]['year'], []).append(self.alum(slug, records))
        if by_year:
            years = sorted(by_year, key=lambda year: -int(year) if year.isdigit() else 0)
            sections.append(self.node('section', [
                self.node('h2', ['Alumni ', self.node('span', str(len(people)))], id='students-alumni'),
                self.node('ol', [self.node('li', [self.node('h3', year or 'Undated'),
                                                  self.node('ul', by_year[year], 'directory-alumni')], 'directory-year')
                                 for year in years], 'directory-timeline'),
            ], 'directory-section directory-alumni-section', **{'aria-labelledby': 'students-alumni'}))
        return '\n'.join(str(node) for node in sections)


class StaffDirectory(Markup):
    """Restyle the hand-written staff page: portrait cards for the team, then the collaborators."""

    def entries(self, section):
        """Return (entry, details) pairs from the three shapes the page's RST produces."""
        block = section.find('blockquote') or section
        definitions = block.find('dl')
        if definitions:
            return [(term, term.find_next_sibling('dd')) for term in definitions.find_all('dt', recursive=False)]
        return [(paragraph, None) for paragraph in block.find_all('p', recursive=False)] or [(block, None)]

    def person(self, entry, details):
        link = next((a for a in entry.find_all('a', href=True) if not a['href'].startswith('mailto:')), None)
        if not link:
            return None
        email = entry.find('a', href=re.compile(r'^mailto:'))
        rest = ' '.join(str(n) if isinstance(n, NavigableString) else plain(n)
                        for n in entry.contents if n is not link and n is not email)
        detail, year = '', ''
        if details:
            emphasis = details.find('em')
            detail = plain(emphasis) if emphasis else ''
            years = re.findall(r'\b(?:19|20)\d{2}\b', plain(details).replace(detail, ''))
            year = years[-1] if years else ''
        return {
            'name': plain(link), 'href': link['href'], 'email': plain(email) if email else '',
            'topic': re.sub(r'^[\s(),–—-]+|[\s(),–—-]+$', '', ' '.join(rest.split())),
            'detail': detail, 'year': year,
        }

    def card(self, person, role, feature):
        slug = re.fullmatch(r'/person/([^/]+)/?', person['href'])
        size = (80, 100) if feature else (56, 70)
        if slug:
            portrait = self.person_image(slug.group(1), person['name'], 'directory-portrait', portrait_path, size)
        else:
            portrait = self.node('span', monogram(person['name']), 'directory-portrait', **{'aria-hidden': 'true'})
        body = [self.node('a', person['name'], 'directory-name', href=person['href']),
                self.node('span', ' · '.join(filter(None, [role, person['year']])), 'directory-meta')]
        for key, cls in [('detail', 'directory-project'), ('topic', 'directory-project')]:
            if person[key]:
                body.append(self.node('span', person[key], cls))
        if person['email']:
            # On narrow cards the address wraps after the @, not inside the domain.
            user, at, domain = person['email'].partition('@')
            text = [user + at, self.node('wbr'), domain] if at else person['email']
            body.append(self.node('a', text, 'directory-email', href='mailto:' + person['email']))
        cls = 'directory-card directory-staff-card' + (' directory-feature' if feature else '')
        return self.node('li', self.node('div', [portrait, self.node('span', body, 'directory-card-body')], cls))

    def collaborator(self, person):
        institution = person['detail'].replace(' - ', ' · ')
        return self.node('li', [
            self.node('span', monogram(person['name']), 'directory-avatar', **{'aria-hidden': 'true'}),
            self.node('div', [self.node('a', person['name'], 'directory-name', href=person['href'])]
                      + [self.node('span', text, cls) for text, cls in
                         [(person['topic'], 'directory-topic'), (institution, 'directory-institution')] if text]),
        ], 'directory-collaborator')

    def render(self):
        groups = []
        for section in self.soup.select('div.section'):
            heading = section.find(re.compile(r'^h[2-6]$'))
            people = [self.person(*pair) for pair in self.entries(section)]
            if not heading or not people or None in people:
                return None  # An unfamiliar layout: leave the page as written.
            groups.append((plain(heading), people))
        if not groups:
            return None
        lead = [paragraph.extract() for paragraph in self.soup.select('.directory-lead')]
        levels = []
        for title, people in (group for group in groups if not COLLABORATORS.search(group[0])):
            role = next((label for pattern, label in STAFF_ROLES if re.search(pattern, title, re.I)), title)
            feature = role == STAFF_ROLES[0][1]
            levels.append(self.node('div', [
                self.node('h3', [title, ' ', self.node('span', str(len(people)))]),
                self.node('ul', [self.card(person, role, feature) for person in people],
                          'directory-cards ' + ('directory-features' if feature else 'directory-staff-cards')),
            ], 'directory-level', **{'data-count': str(len(people))}))
        sections = list(lead)
        if levels:
            team = sum(len(people) for title, people in groups if not COLLABORATORS.search(title))
            sections.append(self.node('section', [
                self.node('h2', ['Laboratory team ', self.node('span', str(team))], id='staff-team'),
                self.node('div', levels, 'directory-levels'),
            ], 'directory-section', **{'aria-labelledby': 'staff-team'}))
        for index, (title, people) in enumerate(group for group in groups if COLLABORATORS.search(group[0])):
            key = 'staff-collaborators' + ('-' + str(index + 1) if index else '')
            sections.append(self.node('section', [
                self.node('h2', [title, ' ', self.node('span', str(len(people)))], id=key),
                self.node('ul', [self.collaborator(person) for person in people], 'directory-collaborators'),
            ], 'directory-section directory-collaborators-section', **{'aria-labelledby': key}))
        return '\n'.join(str(node) for node in sections)


def prepare_staff(page):
    content = StaffDirectory(page).render()
    if content:
        page._content = content
        page.template = 'directory'


def prepare_students(page):
    roster = Path(page.settings['PATH']) / 'data/students.json'
    if not roster.is_file():
        return
    page._content = StudentsDirectory(page, json.loads(roster.read_text(encoding='utf-8'))).render()
    page.template = 'directory'


def prepare_profile(page):
    if isinstance(page, Page) and page.slug == 'students':
        prepare_students(page)
    if isinstance(page, Page) and page.slug == 'staff':
        prepare_staff(page)
    if not isinstance(page, Page) or not str(page.slug).startswith('person/'):
        return
    renderer = ProfileRenderer(page)
    page._content = renderer.render()
    page.template = 'academic-record' if renderer.record_only else 'person'
    page.profile_id = renderer.prefix


def prepare_homepage_mosaic(generator):
    # The homepage RST includes the fragment while the article reader runs.
    update_mosaic(Path(generator.path))


def register():
    signals.article_generator_init.connect(prepare_homepage_mosaic)
    signals.content_object_init.connect(prepare_profile)
    # The output directory is cleaned after content is read, so photos are written once it is final.
    signals.finalized.connect(write_person_images)
