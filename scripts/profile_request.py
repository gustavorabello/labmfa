#!/usr/bin/env python3
"""Prepare an individual LabMFA profile request, optionally as a Gmail draft."""

import argparse
import hashlib
import json
import os
import re
import shlex
import unicodedata
from email import policy
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from pathlib import Path
from string import Template


BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = BASE_DIR / 'templates'
PERSON_DIR = BASE_DIR / 'content/pages/person'
DEFAULT_OUTPUT_DIR = Path('/private/tmp/labmfa-profile-email-drafts')
REQUEST_FROM = 'gustavo.rabello@coppe.ufrj.br'
EMAIL_SUBJECTS = {
    'pt': 'Informações para seu perfil no site do LabMFA',
    'en': 'Information for your profile on the LabMFA website',
}
EMAIL_SUBJECT = EMAIL_SUBJECTS['pt']


def email_subject(language='pt'):
    if language not in EMAIL_SUBJECTS:
        raise ValueError('Choose EMAIL_LANG=pt or EMAIL_LANG=en.')
    return EMAIL_SUBJECTS[language]


def _single_line(value, field):
    value = str(value)
    if '\r' in value or '\n' in value:
        raise ValueError('{} cannot contain line breaks.'.format(field))
    return value.strip()


def _validate_email(email):
    email = _single_line(email, 'Email')
    if not email:
        raise ValueError('Provide a recipient using --email or LABMFA_PROFILE_EMAIL.')
    if not re.fullmatch(r'[^@\s<>(),;:]+@[^@\s<>(),;:]+', email):
        raise ValueError('Provide one valid email address, without a display name or recipient list.')
    try:
        address = Address(addr_spec=email)
    except (ValueError, IndexError, HeaderParseError) as error:
        raise ValueError('Invalid email address: {}'.format(email)) from error
    if not address.username or not address.domain:
        raise ValueError('Invalid email address: {}'.format(email))
    return email


def _full_name(name):
    name = _single_line(name, 'Full name')
    if not name:
        raise ValueError('Provide the student\'s full name using --name or NAME="Full name".')
    return name


def _name_tokens(name):
    value = unicodedata.normalize('NFKD', name)
    value = ''.join(char for char in value if not unicodedata.combining(char))
    ignored = {'da', 'das', 'de', 'do', 'dos', 'prof', 'msc', 'eng'}
    return [token for token in re.findall(r'[a-z0-9]+', value.lower())
            if token not in ignored]


def resolve_identity(email, name=''):
    """Reuse the site's camelCase profile identifier and recorded display name."""
    name = _single_line(name, 'Full name')
    profiles = []
    for path in sorted(PERSON_DIR.glob('*.rst')):
        source = path.read_text(encoding='utf-8')
        display_name = next((line.strip() for line in source.splitlines()
                             if line.strip()), '')
        display_name = re.sub(r'^Prof\.\s*', '', display_name)
        if display_name:
            profiles.append((path.stem, display_name, source))

    if name:
        tokens = _name_tokens(name)
        exact = [item for item in profiles if _name_tokens(item[1]) == tokens]
        matches = exact or [item for item in profiles
                            if len(tokens) >= 2 and len(_name_tokens(item[1])) >= 2
                            and (set(tokens).issubset(_name_tokens(item[1]))
                                 or set(_name_tokens(item[1])).issubset(tokens))]
        # An explicit full name may expand initials in an existing profile.
        if not matches:
            matches = [item for item in profiles
                       if len(tokens) == len(_name_tokens(item[1]))
                       and all(a == b or (len(b) == 1 and a.startswith(b))
                               for a, b in zip(tokens, _name_tokens(item[1])))]
        if len(matches) == 1:
            recorded_name = matches[0][1]
            recorded_tokens = _name_tokens(recorded_name)
            expands_initials = (
                any(len(token) == 1 for token in recorded_tokens)
                and len(tokens) >= len(recorded_tokens)
                and all(len(token) > 1 for token in tokens)
            )
            return name if expands_initials else recorded_name, matches[0][0]
        if len(matches) > 1:
            raise ValueError('Multiple profiles match this name; provide the complete recorded name.')
        if len(tokens) < 2:
            raise ValueError('Provide the student\'s full name, including a family name.')
        slug = tokens[0] + ''.join(token.capitalize() for token in tokens[1:])
        used = {item[0] for item in profiles}
        candidate = slug
        index = 2
        while candidate in used:
            candidate = '{}{}'.format(slug, index)
            index += 1
        return name, candidate

    if email.casefold() == REQUEST_FROM.casefold():
        raise ValueError('This is the advisor\'s review address; provide the student\'s name using NAME="Full student name".')
    email_pattern = re.compile(r'(?<![\w.+-]){}(?![\w.+@-])'.format(re.escape(email)), re.I)
    matches = [item for item in profiles
               if item[0] != 'gustavoRabello' and email_pattern.search(item[2])]
    if len(matches) == 1:
        return matches[0][1], matches[0][0]
    raise ValueError('No unique profile was found for this email; provide NAME="Full name" or --name.')


def render_email_body(name='', template_filename='student-profile.yaml', language='pt'):
    """Render the editable request in Portuguese by default, or in English."""
    email_subject(language)
    name = _full_name(name)
    filename = _single_line(template_filename, 'Attachment filename')
    template_name = 'student-profile-email.en.txt' if language == 'en' else 'student-profile-email.txt'
    source = (TEMPLATE_DIR / template_name).read_text(encoding='utf-8')
    return Template(source).substitute(
        student_name=name.split()[0],
        template_filename=filename,
    )


def write_profile_template(destination, name='', language='pt'):
    """Write an editable YAML template and return its path."""
    email_subject(language)
    name = _full_name(name)
    destination = Path(destination).expanduser()
    template_name = 'student-profile.en.yaml' if language == 'en' else 'student-profile.yaml'
    source = (TEMPLATE_DIR / template_name).read_text(encoding='utf-8')
    contents = Template(source).substitute(
        full_name=json.dumps(name, ensure_ascii=False),
        photo_jpg=json.dumps(destination.stem + '.jpg', ensure_ascii=False),
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(contents, encoding='utf-8')
    return destination


def _recipient_directory(email):
    ascii_email = unicodedata.normalize('NFKD', email).encode('ascii', 'ignore').decode('ascii')
    slug = re.sub(r'[^a-z0-9]+', '-', ascii_email.lower()).strip('-')[:80] or 'aluno'
    digest = hashlib.sha256(email.encode('utf-8')).hexdigest()[:12]
    return '{}-{}'.format(slug, digest)


def prepare_request(email, name='', output_dir=DEFAULT_OUTPUT_DIR, language='pt'):
    """Write local request artifacts without contacting Gmail or building the site."""
    # Validate all supplied header-related values before creating any files.
    email = _validate_email(email)
    subject = email_subject(language)
    name, slug = resolve_identity(email, name)
    body = render_email_body(name, template_filename=slug + '.yaml', language=language)
    destination = Path(output_dir).expanduser().resolve() / _recipient_directory(email)
    paths = {
        'template_path': destination / (slug + '.yaml'),
        'text_path': destination / 'email.txt',
        'eml_path': destination / 'email.eml',
        'payload_path': destination / 'gmail-draft.json',
    }
    template_path = write_profile_template(paths['template_path'], name, language=language)
    payload = {
        'from': REQUEST_FROM,
        'to': email,
        'subject': subject,
        'body': body,
        'attachments': [str(template_path)],
    }
    message = EmailMessage(policy=policy.SMTP)
    message['From'] = REQUEST_FROM
    message['To'] = email
    message['Subject'] = subject
    message.set_content(body)
    message.add_attachment(
        template_path.read_bytes(),
        maintype='application',
        subtype='yaml',
        filename=template_path.name,
    )
    headers = 'Para: {}\nAssunto: {}\n\n{}' if language == 'pt' else 'To: {}\nSubject: {}\n\n{}'
    text = headers.format(email, subject, body)
    paths['text_path'].write_text(text, encoding='utf-8')
    paths['eml_path'].write_bytes(message.as_bytes())
    paths['payload_path'].write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + '\n',
        encoding='utf-8',
    )
    return paths


def _paint(message, color='cyan'):
    if 'NO_COLOR' in os.environ or os.environ.get('TERM') == 'dumb':
        return message
    colors = {'cyan': '36', 'green': '32', 'yellow': '33', 'bold': '1'}
    return '\033[{}m{}\033[0m'.format(colors[color], message)


def _status(message, color='cyan'):
    print(_paint(message, color), flush=True)


def show_commands(email, name='', language='pt', resolve_name=True):
    """Show copyable Makefile calls without preparing files or contacting Gmail."""
    email = _validate_email(email)
    email_subject(language)
    name = _single_line(name, 'Full name')
    placeholder = False
    if resolve_name:
        try:
            student_name, _ = resolve_identity(email, name)
        except ValueError:
            student_name = 'Nome completo do aluno' if language == 'pt' else 'Full student name'
            placeholder = True
    else:
        student_name = _full_name(name)

    # Protect both shell metacharacters and Make's recursive dollar expansion.
    email_argument = shlex.quote(email.replace('$', '$$'))
    name_argument = student_name.replace('\\', '\\\\').replace('$', '\\$\\$')
    name_argument = name_argument.replace('`', '\\`').replace('"', '\\"')
    arguments = 'EMAIL={} NAME="{}"'.format(email_argument, name_argument)
    if language == 'en':
        arguments += ' EMAIL_LANG=en'
    _status('[1] Preparar o e-mail e o YAML localmente:' if language == 'pt'
            else '[1] Prepare the email and YAML attachment locally:')
    _status('make profile-email {}'.format(arguments), 'bold')
    print()
    _status('[2] Criar um rascunho no Gmail, sem enviar:' if language == 'pt'
            else '[2] Create an unsent Gmail draft:')
    _status('make profile-email-draft {}'.format(arguments), 'bold')
    if placeholder:
        print()
        _status('Substitua "Nome completo do aluno" pelo nome do aluno.' if language == 'pt'
                else 'Replace "Full student name" with the student\'s full name.', 'yellow')
    if language == 'pt':
        print()
        _status('Para escrever em inglês, acrescente EMAIL_LANG=en ao comando.', 'yellow')


def show_name_commands(hint, language='pt'):
    """Explain profile requests for a first-name goal, without choosing a student."""
    hint = _single_line(hint, 'Name hint')
    goals = os.environ.get('LABMFA_PROFILE_MAKE_GOALS')
    if goals is not None and hint not in goals.split():
        raise ValueError('No rule to make target {!r}.'.format(hint))
    normalized = unicodedata.normalize('NFC', hint)
    if not normalized or not all(part.isalpha() for part in re.split(r"[-'’]", normalized)):
        raise ValueError('Use a simple first name containing letters, hyphens or apostrophes.')
    email_subject(language)
    first_name = normalized[0].upper() + normalized[1:]
    example_name = '{} {}'.format(first_name, 'Sobrenome' if language == 'pt' else 'Surname')
    _status('Para solicitar um perfil, informe o e-mail e o nome completo do aluno.' if language == 'pt'
            else 'To request a profile, provide the student\'s email and full name.')
    _status('Substitua o endereço e o nome completo nos exemplos abaixo.' if language == 'pt'
            else 'Replace the address and full name in the examples below.', 'yellow')
    print()
    show_commands('aluno@exemplo.br', example_name, language=language, resolve_name=False)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Prepare a LabMFA profile request; never sends email.')
    parser.add_argument('--email', default=os.environ.get('LABMFA_PROFILE_EMAIL', ''),
                        help='one recipient (or LABMFA_PROFILE_EMAIL)')
    parser.add_argument('--name', default=os.environ.get('LABMFA_PROFILE_NAME', ''),
                        help='full name; required if the recipient has no unique existing profile')
    parser.add_argument('--name-hint', default=os.environ.get('LABMFA_PROFILE_HINT', ''),
                        help='first-name hint for profile request guidance')
    parser.add_argument('--language', choices=('pt', 'en'),
                        default=os.environ.get('LABMFA_PROFILE_LANGUAGE', 'pt'),
                        help='request language (default: pt)')
    parser.add_argument('--output-dir',
                        default=os.environ.get('LABMFA_PROFILE_OUTPUT_DIR', str(DEFAULT_OUTPUT_DIR)),
                        help='directory for generated files')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--gmail-draft', action='store_true',
                        help='also create an unsent Gmail draft')
    action.add_argument('--show-commands', action='store_true',
                        help='show the exact Makefile calls without preparing files or contacting Gmail')
    action.add_argument('--show-name-commands', action='store_true',
                        help='show profile request guidance for a first name without preparing files')
    args = parser.parse_args(argv)
    try:
        if args.show_name_commands:
            show_name_commands(args.name_hint, language=args.language)
            return
        if args.show_commands:
            show_commands(args.email, args.name, language=args.language)
            return
        total = 3 if args.gmail_draft else 2
        _status('[1/{}] Preparando solicitação de perfil...'.format(total) if args.language == 'pt'
                else '[1/{}] Preparing profile request...'.format(total))
        paths = prepare_request(args.email, args.name, args.output_dir, language=args.language)
        _status('[2/{}] E-mail e anexo YAML preparados.'.format(total) if args.language == 'pt'
                else '[2/{}] Email and YAML attachment prepared.'.format(total), 'green')
    except ValueError as error:
        parser.error(str(error))
    except OSError as error:
        parser.exit(1, 'Could not prepare the request: {}\n'.format(error))

    if args.gmail_draft:
        if __package__:
            from . import gmail_profile_draft
        else:
            import gmail_profile_draft
        payload = json.loads(paths['payload_path'].read_text(encoding='utf-8'))
        _status('[3/3] Criando rascunho no Gmail...' if args.language == 'pt'
                else '[3/3] Creating Gmail draft...')
        try:
            gmail_profile_draft.create_draft(
                payload,
                os.environ.get('LABMFA_GMAIL_CREDENTIALS', str(gmail_profile_draft.DEFAULT_CREDENTIALS)),
                os.environ.get('LABMFA_GMAIL_TOKEN', str(gmail_profile_draft.DEFAULT_TOKEN)),
            )
        except Exception as error:
            parser.exit(1, 'Could not create the Gmail draft: {}\n'.format(error))
        _status('✓ Rascunho criado no Gmail, sem envio.' if args.language == 'pt'
                else '✓ Gmail draft created, without sending.', 'green')
    else:
        _status('✓ Arquivos preparados com sucesso.' if args.language == 'pt'
                else '✓ Files prepared successfully.', 'green')
    return paths


if __name__ == '__main__':
    main()
