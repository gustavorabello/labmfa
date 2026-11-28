#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Create Gmail drafts for LabMFA profile requests.

The script intentionally creates drafts instead of sending messages. This keeps
the final send action inside Gmail, where the recipient and content can be
reviewed before delivery.
"""

import argparse
import base64
import json
import mimetypes
import os
import sys
from email.message import EmailMessage
from pathlib import Path

SCOPES = ['https://www.googleapis.com/auth/gmail.compose']
DEFAULT_CONFIG_DIR = Path.home() / '.config/labmfa'
DEFAULT_CREDENTIALS = DEFAULT_CONFIG_DIR / 'gmail-credentials.json'
DEFAULT_TOKEN = DEFAULT_CONFIG_DIR / 'gmail-token.json'


def load_google_client(credentials_path, token_path):
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError as error:
        raise RuntimeError(
            'Missing Gmail API dependencies. Install with:\n'
            '  python -m pip install --upgrade '
            'google-api-python-client google-auth-httplib2 '
            'google-auth-oauthlib\n'
            'Missing module: {}'.format(error.name)
        ) from error

    credentials_path = Path(credentials_path).expanduser()
    token_path = Path(token_path).expanduser()

    creds = None
    if token_path.exists():
        try:
            creds = Credentials.from_authorized_user_file(token_path, SCOPES)
        except (OSError, ValueError) as error:
            raise RuntimeError('Could not read the Gmail OAuth token file: {}'.format(token_path)) from error

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as error:
                raise RuntimeError('Could not refresh Gmail OAuth authorization. Reauthorize the account.') from error
        else:
            if not credentials_path.exists():
                raise RuntimeError(
                    'Gmail OAuth credentials not found: {}\n'
                    'Create a Desktop OAuth client in Google Cloud, enable the Gmail '
                    'API, and save the downloaded JSON there. You can also set '
                    'LABMFA_GMAIL_CREDENTIALS to another path.'.format(credentials_path)
                )
            try:
                from google_auth_oauthlib.flow import InstalledAppFlow
            except ImportError as error:
                raise RuntimeError('Install google-auth-oauthlib to authorize the Gmail account.') from error
            try:
                flow = InstalledAppFlow.from_client_secrets_file(credentials_path, SCOPES)
                creds = flow.run_local_server(port=0)
            except Exception as error:
                raise RuntimeError('Gmail OAuth authorization did not complete.') from error

        try:
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(creds.to_json(), encoding='utf-8')
        except OSError as error:
            raise RuntimeError('Could not save the Gmail OAuth token file: {}'.format(token_path)) from error

    try:
        return build('gmail', 'v1', credentials=creds)
    except Exception as error:
        raise RuntimeError('Could not initialize the Gmail API client.') from error


def build_message(payload):
    message = EmailMessage()
    message['From'] = payload['from']
    if payload.get('to'):
        message['To'] = payload['to']
    message['Subject'] = payload['subject']
    message.set_content(payload['body'])

    for attachment in payload.get('attachments', []):
        path = Path(attachment).expanduser()
        content_type, _ = mimetypes.guess_type(path)
        maintype, subtype = (
            content_type.split('/', 1)
            if content_type else ('application', 'octet-stream')
        )
        message.add_attachment(
            path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=path.name,
        )

    raw = base64.urlsafe_b64encode(message.as_bytes()).decode('utf-8')
    return {'message': {'raw': raw}}


def create_draft(payload, credentials_path, token_path, backend=None):
    backend = backend if backend is not None else os.environ.get('LABMFA_GMAIL_BACKEND', 'auto')
    if backend not in {'auto', 'oauth', 'codex'}:
        raise ValueError('Choose Gmail backend auto, oauth or codex.')
    if backend == 'auto':
        has_oauth = Path(token_path).expanduser().exists() or Path(credentials_path).expanduser().exists()
        backend = 'oauth' if has_oauth else 'codex'
    if backend == 'codex':
        try:
            if __package__:
                from . import codex_gmail_draft
            else:
                import codex_gmail_draft
        except ImportError as error:
            raise RuntimeError('The Codex Gmail draft bridge is unavailable.') from error
        return codex_gmail_draft.create_draft(payload)

    service = load_google_client(credentials_path, token_path)
    message = build_message(payload)
    try:
        return service.users().drafts().create(userId='me', body=message).execute()
    except Exception as error:
        # Never retry with another backend after an API call: it may have succeeded.
        raise RuntimeError('Gmail draft creation failed. Check Gmail drafts before retrying.') from error


def main():
    parser = argparse.ArgumentParser(
        description='Create a Gmail draft with the LabMFA profile request.')
    parser.add_argument('--payload', required=True,
                        help='JSON payload produced by build.py')
    parser.add_argument('--backend', choices=('auto', 'oauth', 'codex'),
                        default=os.environ.get('LABMFA_GMAIL_BACKEND', 'auto'),
                        help='draft backend (default: auto)')
    parser.add_argument(
        '--credentials',
        default=os.environ.get('LABMFA_GMAIL_CREDENTIALS',
                               str(DEFAULT_CREDENTIALS)),
        help='OAuth Desktop credentials JSON')
    parser.add_argument(
        '--token',
        default=os.environ.get('LABMFA_GMAIL_TOKEN', str(DEFAULT_TOKEN)),
        help='OAuth token cache JSON')
    args = parser.parse_args()

    payload = json.loads(Path(args.payload).read_text(encoding='utf-8'))
    try:
        draft = create_draft(payload, args.credentials, args.token, backend=args.backend)
    except (RuntimeError, ValueError) as error:
        sys.exit(str(error))
    print('Gmail draft created: {}'.format(draft.get('id')))
    print('Open Gmail drafts: https://mail.google.com/mail/u/0/#drafts')


if __name__ == '__main__':
    main()
