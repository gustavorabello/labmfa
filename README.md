# labmfa
Fluid Mechanics and Aerodynamics Laboratory

## Cleanup

`make clean` removes the generated site in `output.nosync` and automatically
moves identical iCloud copies (`name 2.ext`, `name 3.ext`, etc.) to the Trash.
The original must exist beside the copy. Git-tracked files and copies with
different contents are kept. Use `make dedupe` to preview candidates; the
explicit `make dedupe-apply` command also moves differing copies to the Trash.

## Individual profiles and supervision

Registered pages under `content/pages/person/` use the shared profile layout through
`plugins/labmfa_profiles.py` and `Flex/templates/person.html`. Edit the existing
RST files as before: biographies, academic information, interests, references,
photos and links remain their source of truth. The layout is applied during
Pelican rendering, including to new profiles, and does not rewrite their content.

Run `make publish` to publish profile changes. Pelican refreshes the team
mosaic before rendering the homepage in preview and production builds. The
photo URL in the mosaic changes when the image contents change, even when
the filename stays the same. The publisher synchronizes the updated photo
and the pages that embed the mosaic in the same run.

Publications appear in full as two compact columns of cards, with journals
first, followed by theses and dissertations, books and chapters, and other work.
Research themes are counted against each work's title, abstract and author
keywords; the cloud shows the themes that recur most. Selecting a theme lists
the matching works by year, newest first. **All publications** restores the
grouped list. Without JavaScript, every reference remains visible.

Abstracts and keywords come from the versioned
`content/data/publication-text.json`, which `build.py --update-publications`
(and so the usual `make` build) writes from AcademicDB. Thesis and project
abstracts come from the supervision index below.

Every `make publish` reads the current publication records and author aliases
from `~/projects/academicDB/sources/` before building the production site.
Set `ACADEMIC_DB_DIR` to use a different checkout. When a paper uses a different
byline from the author's site profile, add that byline to the person's
`aliases` in AcademicDB. The next build uses it for the publication list and
the homepage counts, including changes that have yet to be committed.

Bodstein's profile also uses the public bibliography from his Lattes CV.
To refresh the saved bibliography, open his CV, save the page as HTML and run
`python scripts/import_bodstein_lattes.py /path/to/cv.html` in the Pelican
environment. The importer writes the journal articles, full conference papers
and abstracts to `content/data/bodstein-lattes.json`. The next full build
combines these records with AcademicDB and gives the AcademicDB citation
priority for shared works. Student coauthors receive a citation when they are
on the lab roster or have an editorial profile and a documented advising
relationship at the lab. Each signature must resolve to one profile.

The students page lists current researchers as portrait cards by level and
alumni on a timeline by year. `build.py --update-publications` writes its roster
to the versioned `content/data/students.json`, alongside the RST list in
`content/pages/students.rst`, which remains the fallback. The introductory
paragraph above the generated block of that file is editable. Small portraits
and avatars are cropped from the profile photos at build time (Pillow);
without Pillow, initials are shown instead.

The staff page stays hand-written in `content/pages/staff.rst`, and the plugin
lays it out with the same cards: keep each section's entries in the existing
form (a name link, then the e-mail in parentheses or `-- topic`, with the
italic detail and year on the indented line). Sections whose heading mentions
collaborators become the collaborator list. If an entry does not follow this
form, the page is shown exactly as written. Both pages use
`Flex/templates/directory.html` and `content/css/people-directory.css`.

The faculty supervision lists, split into active students and alumni, read the
versioned `content/data/person-advising.json`. Refresh it from the local AcademicDB and the
existing thesis page with:

```sh
python profile_advising.py
```

The usual `make` build also refreshes this index. Alumni includes every
documented completion, grouped by level. Each person counts once in the
total and once per level, even with multiple years of supervision. Long TCC
lists scroll within the panel. IC and TCC are separate categories.

When a TCC title page establishes a supervision missing from the catalog,
`content/data/advising-supplements.json` supplies the reviewed fields keyed
by AcademicDB ID. Only explicitly listed evidence records are included.
The two co-supervision labels for the joint 2017 UERJ project follow the
manuscript's title page. The catalog note retains the different attribution
in the university declaration.

Names link to available UFRJ work records or LabMFA profiles. Other alumni
appear as plain text. An external degree alone does not generate a new
page. Unregistered UFRJ IC/TCC records use the standalone
`Flex/templates/academic-record.html` layout. These hidden pages stay out of
the student directory, homepage mosaic and team statistics. The student's
corresponding personal-site record is linked when its exact URL is available.

`profile_policy.py` distinguishes editorial profiles from automatic records.
The latter have `profile_kind: academic-record`, `profile_registration: record`
and `status: hidden` metadata. After receiving and reviewing an actual profile,
set `profile_registration: registered`, remove the `profile_kind` and `template`
record overrides, and set `status: published`. `show_on_homepage: no` explicitly
keeps an otherwise registered profile out of the mosaic. `labmfa_member: no`
marks a supervision from outside the laboratory's UFRJ period (for example,
an EPFL or UERJ thesis). The supervision remains in Alumni without a link,
and any existing page stays outside the students directory, the team numbers
and the mosaic. A photo alone never establishes membership.

Only automatically generated IC/TCC pages are converted to the factual format;
registered biographies are preserved. This step does not contact students
or create email drafts. If AcademicDB is unavailable, the committed index is
retained, and `make html` can render it without AcademicDB.

Profile styles and interactions live in `content/css/person-profile.css` and
`Flex/static/person-profile.js`. They load only on individual profile pages.
The script is served under `/theme/`, since the SFTP account cannot create new
directories at the server's site root.
The Python environment includes Beautiful Soup (`beautifulsoup4`, in
`conda.yaml`) for preserving and reorganizing the rendered RST markup.

## Request a student profile

To display the exact commands for a recipient, type the email as the target:

```sh
make student@example.org
```

This only prints the `profile-email` and `profile-email-draft` calls: it creates
no files and does not contact Gmail. A known student's recorded name is
included automatically; otherwise, replace the displayed name placeholder
with the student's full name.

A first name also displays the steps and example commands:

```sh
make matheus
```

This displays `NAME="Matheus Sobrenome"` and an example email address to replace.
It does not choose a student based on the first name or create any files.

Python prepares the email and attachment, with Makefile shortcuts:

```sh
make profile-email EMAIL=student@example.org NAME="Full student name"
```

Portuguese is the default for the email, subject and YAML instructions.
To choose English, add `EMAIL_LANG=en`:

```sh
make profile-email EMAIL=student@example.org NAME="Full student name" EMAIL_LANG=en
```

The greeting always uses the first name, such as `Nobre Matheus,`, with no
closing signature. The YAML keeps the full name: `NAME="Matheus Braga"`
produces `matheusBraga.yaml` with `full_name: "Matheus Braga"`.
For an existing profile, the command reuses its recorded full name and
camelCase identifier, such as `fabioGasparJr.yaml`. `NAME` may be omitted when
the email uniquely identifies an existing student profile. For a new student,
provide the full name; the identifier follows the site's camelCase convention.
The YAML already contains the full name and expected JPG filename. YAML keys
remain the same in both languages, preserving a single data format.

The recipient address and student identity are separate. When using the
advisor's address to review a draft, supply the student's name explicitly;
the script never infers the advisor as the student:

```sh
make profile-email EMAIL=gustavo.rabello@coppe.ufrj.br NAME="Full student name"
```

The academic defaults are PEM/COPPE, UFRJ, the Department of Mechanical
Engineering and Prof. Gustavo Rabello dos Anjos as advisor. Students should
confirm these details, add a co-advisor when applicable and provide exactly
five research interests. The YAML includes institutional/advisor references
and preformatted LinkedIn, ORCID and Lattes profile URLs to complete.

The command displays colored progress steps and generates an `.eml` message
with the YAML attached, a `.txt` copy and a Gmail JSON payload. It does not print
the email body or YAML contents to the terminal. Set `NO_COLOR=1` to disable
colors; `TERM=dumb` also disables them. Files are stored in a
recipient-specific folder inside `/private/tmp/labmfa-profile-email-drafts`;
set `PROFILE_EMAIL_DIR=/path` to choose another destination. Local generation
uses only the Python standard library, needs no Gmail access and does not
build the site.

To create an unsent Gmail draft:

```sh
make profile-email-draft EMAIL=student@example.org NAME="Full student name"
```

This target also accepts `EMAIL_LANG=en`.

The default `GMAIL_BACKEND=auto` uses existing local Gmail OAuth credentials
or a renewable token when available. Otherwise it uses the Gmail account
already connected to Codex through a direct local app-server connection.
The Codex CLI must be installed and signed in, with the Gmail plugin connected.
This mode does not run an AI turn and does not require a separate Google Cloud
project. Set `LABMFA_CODEX_BIN` if `codex` is not on your PATH. The script checks
the actual Gmail tool result before reporting success. Its only Gmail write
operation is draft creation; it never calls a send operation or changes your
Codex configuration. Nothing is sent automatically.

To choose the connection explicitly:

```sh
make profile-email-draft EMAIL=student@example.org NAME="Full student name" GMAIL_BACKEND=codex
make profile-email-draft EMAIL=student@example.org NAME="Full student name" GMAIL_BACKEND=oauth
```

The optional `oauth` backend requires `google-api-python-client`,
`google-auth-httplib2` and `google-auth-oauthlib`. For the first authorization,
enable the Gmail API in your Google Cloud project, create a Desktop OAuth
client and save its JSON to `~/.config/labmfa/gmail-credentials.json`. The script
opens OAuth consent and saves the token to `~/.config/labmfa/gmail-token.json`.
A valid or renewable token can subsequently be used without the client JSON.
Override these paths with `LABMFA_GMAIL_CREDENTIALS` and `LABMFA_GMAIL_TOKEN`.

If creation cannot be confirmed, the script keeps the local `.eml` and YAML and
reports an error. Check Gmail drafts before repeating an uncertain request.

Edit the Portuguese text and requested fields in
`templates/student-profile-email.txt` and `templates/student-profile.yaml`.
The English versions are `templates/student-profile-email.en.txt` and
`templates/student-profile.en.yaml`.
The student should reply with the completed YAML and JPG photo as separate
attachments.
