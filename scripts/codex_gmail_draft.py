#!/usr/bin/env python3
"""Create an unsent draft using the Gmail account already connected to Codex."""

import base64
import html
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
GMAIL_APP_ID = 'connector_2128aebfecb84f64a069897515042a44'


def draft_arguments(payload):
    """Prepare exact MIME arguments, including the original attachment bytes."""
    body = payload['body']
    escaped = html.escape(body)
    paragraphs = []
    for block in escaped.split('\n\n'):
        linked = re.sub(r'https://[^\s<]+', lambda match:
                        '<a href="{0}">{0}</a>'.format(match.group()), block)
        paragraphs.append('<p>{}</p>'.format(linked.replace('\n', '<br>')))
    parts = [{
        'mime_type': 'multipart/alternative',
        'parts': [
            {'mime_type': 'text/plain', 'charset': 'UTF-8',
             'body': {'content': body}},
            {'mime_type': 'text/html', 'charset': 'UTF-8',
             'body': {'content': '<html><body>{}</body></html>'.format(''.join(paragraphs))}},
        ],
    }]
    for filename in payload.get('attachments', []):
        path = Path(filename).expanduser()
        if path.suffix.lower() not in ('.yaml', '.yml'):
            raise ValueError('A ponte de perfis aceita apenas anexos YAML.')
        parts.append({
            'mime_type': 'application/yaml',
            'filename': path.name,
            'content_disposition': 'attachment',
            'body': {'base64_url_content': base64.urlsafe_b64encode(path.read_bytes()).decode('ascii')},
        })
    arguments = {
        'to': payload.get('to', ''),
        'subject': payload['subject'],
        'payload': {'mime_type': 'multipart/mixed', 'parts': parts},
    }
    if payload.get('from'):
        arguments['from_address'] = payload['from']
    return arguments


class _CodexClient:
    """Small JSON-RPC client; no model turn or shell command is requested."""

    def __enter__(self):
        executable = os.environ.get('LABMFA_CODEX_BIN') or shutil.which('codex')
        if not executable:
            raise RuntimeError(
                'Codex CLI não encontrado. Entre no Codex e conecte o Gmail, ou '
                'configure as credenciais locais para usar GMAIL_BACKEND=oauth.')
        self.process = subprocess.Popen(
            [executable, 'app-server', '--stdio'], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding='utf-8', errors='replace', cwd=str(BASE_DIR))
        self.inbox = queue.Queue()
        self.sequence = 0
        threading.Thread(target=self._read, daemon=True).start()
        return self

    def _read(self):
        try:
            for line in self.process.stdout:
                try:
                    self.inbox.put(json.loads(line))
                except ValueError:
                    continue
        finally:
            self.inbox.put(None)

    def send(self, message):
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + '\n')
        self.process.stdin.flush()

    def request(self, method, params, timeout=90):
        self.sequence += 1
        ident = self.sequence
        self.send({'id': ident, 'method': method, 'params': params})
        deadline = time.monotonic() + timeout
        while True:
            try:
                message = self.inbox.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty as error:
                raise TimeoutError('Tempo de espera excedido na conexão Codex/Gmail.') from error
            if message is None:
                raise RuntimeError('A conexão Codex foi encerrada. Confira o login e a conexão Gmail no Codex.')
            if 'method' in message and 'id' in message:
                self.send({'id': message['id'], 'error': {
                    'code': -32601, 'message': 'This client does not accept interactive authorization requests.'}})
                raise RuntimeError('A conexão requer autorização interativa. Abra o Codex e autorize o Gmail.')
            if message.get('id') != ident:
                continue
            if 'error' in message:
                raise RuntimeError('Falha na conexão Codex/Gmail durante {}. Confira o login e a conexão Gmail no Codex.'.format(method))
            return message.get('result')

    def __exit__(self, exc_type, exc_value, traceback):
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()


def _tool_data(result):
    """Read structured MCP output, including servers returning JSON as text."""
    if not isinstance(result, dict) or result.get('isError') or result.get('is_error'):
        raise RuntimeError('O Gmail retornou uma falha na operação solicitada.')
    data = result.get('structuredContent') or result.get('structured_content')
    if isinstance(data, dict):
        return data
    for part in result.get('content', []):
        if part.get('type') != 'text':
            continue
        try:
            data = json.loads(part.get('text', ''))
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    raise RuntimeError('O Gmail não retornou uma confirmação verificável.')


def create_draft(payload):
    arguments = draft_arguments(payload)
    creating = False
    try:
        with _CodexClient() as client:
            client.request('initialize', {
                'clientInfo': {'name': 'labmfa_gmail', 'version': '0.1.0'},
                'capabilities': {'experimentalApi': True},
            })
            client.send({'method': 'initialized', 'params': {}})
            thread = client.request('thread/start', {
                'ephemeral': True, 'cwd': str(BASE_DIR), 'sandbox': 'read-only',
            })
            thread_id = thread['thread']['id']
            base = {'threadId': thread_id, 'server': 'codex_apps'}
            profile = _tool_data(client.request('mcpServer/tool/call', {
                **base, 'tool': 'gmail.get_profile', 'arguments': {},
            }))
            if payload.get('from') and profile.get('email', '').casefold() != payload['from'].casefold():
                raise RuntimeError('A conta Gmail conectada ao Codex difere do remetente do modelo.')
            # This is the only write operation. Never retry an uncertain response.
            creating = True
            result = _tool_data(client.request('mcpServer/tool/call', {
                **base, 'tool': 'gmail.create_draft', 'arguments': arguments,
            }))
            message = result.get('message') or {}
            labels = message.get('label_ids') or message.get('labelIds') or []
            if not result.get('id') or 'DRAFT' not in labels:
                raise RuntimeError('O Gmail não confirmou que a mensagem é um rascunho.')
            return result
    except (OSError, RuntimeError, TimeoutError, KeyError, TypeError) as error:
        if creating:
            raise RuntimeError(
                'Não foi possível confirmar a criação do rascunho. Confira os rascunhos '
                'no Gmail antes de repetir o comando; os arquivos locais foram preservados.') from error
        if isinstance(error, RuntimeError):
            raise
        raise RuntimeError('Não foi possível conectar ao Gmail pelo Codex: {}'.format(error)) from error
