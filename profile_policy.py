"""Editorial registration rules, independent of academic supervision records.

A source file or a photograph is not evidence of laboratory membership. These
helpers decide where an existing profile may be listed; they do not infer a
person's affiliation from their institution, research topic, or year.
"""

from pathlib import Path
import re


GENERATED_PROFILE_MARKERS = (
    '.. AUTO-GENERATED GENERIC PROFILE:',
    '.. Profile created from documented academic work;',
)


def metadata_value(source, key, default=''):
    """Read an explicit, unindented RST metadata field, case-insensitively."""
    match = re.search(r'^:' + re.escape(key) + r':[ \t]*([^\r\n]*)$',
                      source or '', flags=re.MULTILINE | re.IGNORECASE)
    return match.group(1).strip() if match else default


def metadata_bool(source, key):
    """Return an explicit boolean override, or None when it is unspecified."""
    value = metadata_value(source, key).casefold()
    if value in {'yes', 'true', '1', 'on'}:
        return True
    if value in {'no', 'false', '0', 'off'}:
        return False
    return None


def is_academic_record(source):
    return metadata_value(source, 'profile_kind').casefold() == 'academic-record'


def is_registered_profile(source):
    """Distinguish editorial profiles from automatically imported work records."""
    if not source or not source.strip() or is_academic_record(source):
        return False
    registration = metadata_value(source, 'profile_registration').casefold()
    if registration == 'registered':
        return True
    if registration == 'record':
        return False
    return not any(marker.casefold() in source.casefold()
                   for marker in GENERATED_PROFILE_MARKERS)


def is_labmfa_member(source):
    """Honor an explicit ``:labmfa_member: no`` editorial opt-out.

    It marks supervisions from outside the laboratory's UFRJ period (for
    example, an EPFL or UERJ thesis): the profile page and the faculty
    supervision history remain, but the person is not listed as a LabMFA
    student or counted in its team numbers and mosaic.
    """
    return metadata_bool(source, 'labmfa_member') is not False


def is_ufrj_supervision(record):
    school = record.get('school') or record.get('personal_institution') or ''
    return bool(re.search(r'\b(?:UFRJ|Universidade Federal do Rio de Janeiro|'
                          r'Federal University of Rio de Janeiro)\b', school, re.I))


def can_generate_student_page(record):
    """A degree earned elsewhere does not warrant creating a LabMFA page."""
    return (record.get('status') != 'alumni'
            or not (record.get('school') or record.get('personal_institution'))
            or is_ufrj_supervision(record))


def can_link_supervision(source, records):
    """Link UFRJ work records and LabMFA profiles, never a missing page."""
    if not source or metadata_value(source, 'status').casefold() == 'draft':
        return False
    return (any(is_ufrj_supervision(record) for record in records)
            or (is_registered_profile(source) and is_labmfa_member(source)))


def show_on_homepage(source):
    """Keep records out of the team mosaic and honor an editorial opt-out."""
    return (is_registered_profile(source)
            and is_labmfa_member(source)
            and metadata_bool(source, 'show_on_homepage') is not False)


def list_roster_records(records, person_dir):
    """Filter display lists without changing the complete academic inventory.

    Every roster link needs a page. IC and TCC entries also need registration,
    and an academic-record page is never a roster profile.
    """
    person_dir = Path(person_dir)
    sources = {}
    result = []
    for record in records:
        slug = record['slug']
        if slug not in sources:
            path = person_dir / (slug + '.rst')
            sources[slug] = path.read_text(encoding='utf-8') if path.is_file() else ''
        source = sources[slug]
        if not source or is_academic_record(source) or not is_labmfa_member(source):
            continue
        if record['category'] in {'ic', 'tcc'} and not is_registered_profile(source):
            continue
        result.append(record)
    return result
