"""
ComRad server client (PocketBase on Jase's Pi 5, handoff section 5).

Plain urllib, JSON in / JSON out. Two kinds of failure:
  NoSignal     the server could not be reached (no Wi-Fi, DNS, timeout):
               outgoing transmissions wait in the outbox
  ServerError  the server answered with a refusal; its message is a short
               upper-case text that can be shown as it is
"""
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
import uuid

DEFAULT_URL = 'https://atlas.atlasradiovision.com'
USER_AGENT = 'ComRad-Atlas/1'
TIMEOUT = 20


class NoSignal(Exception):
    pass


class ServerError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _message(status, body):
    try:
        d = json.loads(body.decode('utf-8', 'replace'))
    except Exception:
        return f'SERVER ERROR {status}'
    msg = str(d.get('message') or f'SERVER ERROR {status}')
    data = d.get('data') or {}
    if isinstance(data, dict) and data:
        first = next(iter(data.values()))
        if isinstance(first, dict) and first.get('message'):
            msg = f"{msg} {first['message']}"
    return msg.upper()


class Client:
    def __init__(self, base=DEFAULT_URL, token=None):
        self.base = base.rstrip('/')
        self.token = token

    # ── plumbing ──
    def _req(self, method, path, body=None, headers=None, raw=False, timeout=TIMEOUT):
        h = {'User-Agent': USER_AGENT, 'Accept': 'application/json'}
        if self.token:
            h['Authorization'] = self.token
        data = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                data = bytes(body)
            else:
                data = json.dumps(body).encode('utf-8')
                h['Content-Type'] = 'application/json'
        if headers:
            h.update(headers)
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out = r.read()
        except urllib.error.HTTPError as e:
            try:
                body = e.read()
            except Exception:
                body = b''
            raise ServerError(e.code, _message(e.code, body))
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
            raise NoSignal(str(e))
        if raw:
            return out
        if not out:
            return None
        try:
            return json.loads(out.decode('utf-8'))
        except ValueError:
            return None

    def get(self, path):
        return self._req('GET', path)

    def post(self, path, body=None):
        return self._req('POST', path, body if body is not None else {})

    # ── accounts ──
    def callsign_free(self, callsign):
        r = self.get('/api/atlas/callsign-free?c=' + urllib.parse.quote(callsign))
        return bool((r or {}).get('free'))

    def sign_up(self, email, secret, callsign, public_key, key_box):
        return self.post('/api/collections/users/records', {
            'email': email, 'password': secret, 'passwordConfirm': secret,
            'callsign': callsign, 'public_key': public_key, 'key_box': key_box})

    def login(self, email, secret):
        """-> record; keeps the token."""
        r = self.post('/api/collections/users/auth-with-password',
                      {'identity': email, 'password': secret})
        self.token = r['token']
        return r['record']

    def refresh(self):
        r = self.post('/api/collections/users/auth-refresh')
        self.token = r['token']
        return r['record']

    def change_password(self, secret, key_box):
        return self.post('/api/atlas/password', {'password': secret, 'key_box': key_box})

    def change_callsign(self, new, old_secret, new_secret, key_box):
        return self.post('/api/atlas/callsign', {'callsign': new, 'old': old_secret,
                                                 'password': new_secret, 'key_box': key_box})

    def recovery(self):
        return (self.get('/api/atlas/recovery') or {}).get('email', '')

    def set_recovery(self, email, box=None, secret=None):
        body = {'email': email}
        if email:
            body.update({'box': box, 'secret': secret})
        return (self.post('/api/atlas/recovery', body) or {}).get('email', '')

    def forgot(self, callsign):
        return self.post('/api/atlas/forgot', {'callsign': callsign})

    def notice(self):
        return self.get('/api/atlas/notice') or {}

    def heartbeat(self):
        return self.post('/api/atlas/heartbeat')

    # ── comrades ──
    def comrades(self):
        return self.get('/api/atlas/comrades') or []

    def invite(self, callsign):
        return (self.post('/api/atlas/invite', {'callsign': callsign}) or {}).get('result', '')

    def answer(self, user_id, accept):
        return self.post('/api/atlas/answer', {'id': user_id, 'accept': bool(accept)})

    def remove(self, user_id):
        return self.post('/api/atlas/remove', {'id': user_id})

    # ── transmitting ──
    def upload(self, sender, recipient, kind, mode, seconds, blob):
        boundary = '----comrad' + uuid.uuid4().hex
        parts = []
        for k, v in (('sender', sender), ('recipient', recipient), ('kind', kind),
                     ('mode', mode), ('seconds', f'{seconds:.3f}')):
            parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n'
                          f'{v}\r\n').encode('utf-8'))
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                      f'filename="tx.bin"\r\nContent-Type: application/octet-stream\r\n\r\n').encode('utf-8'))
        parts.append(bytes(blob))
        parts.append(f'\r\n--{boundary}--\r\n'.encode('utf-8'))
        body = b''.join(parts)
        return self._req('POST', '/api/collections/transmissions/records', body,
                         headers={'Content-Type': f'multipart/form-data; boundary={boundary}'},
                         timeout=120)

    def sent(self):
        return self.get('/api/atlas/sent') or []

    # ── receiving ──
    def inbox(self):
        return self.get('/api/atlas/inbox') or []

    def file_token(self):
        return (self.post('/api/files/token') or {}).get('token', '')

    def download(self, tx_id, name, token):
        path = (f'/api/files/transmissions/{urllib.parse.quote(tx_id)}/'
                f'{urllib.parse.quote(name)}?token={urllib.parse.quote(token)}')
        return self._req('GET', path, raw=True, timeout=120)

    def fetched(self, tx_id):
        return self.post(f'/api/atlas/fetched/{urllib.parse.quote(tx_id)}')

    def heard(self, tx_id):
        return self.post(f'/api/atlas/heard/{urllib.parse.quote(tx_id)}')

    def delete_tx(self, tx_id):
        return self._req('DELETE', f'/api/collections/transmissions/records/{urllib.parse.quote(tx_id)}')

    # ── groups (handoff 4d) ──
    def groups(self):
        return self.get('/api/atlas/groups') or []

    def group(self, gid):
        return self.get('/api/atlas/group/' + urllib.parse.quote(gid)) or {}

    def group_free(self, name):
        return bool((self.get('/api/atlas/group-free?n=' + urllib.parse.quote(name)) or {}).get('free'))

    def group_new(self, name, access, mode, invite):
        return self.post('/api/atlas/group-new', {'name': name, 'access': access, 'mode': mode,
                                                  'invite': list(invite)}) or {}

    def group_join(self, name):
        return self.post('/api/atlas/group-join', {'name': name}) or {}

    def group_answer(self, gid, accept):
        return self.post('/api/atlas/group-answer', {'id': gid, 'accept': bool(accept)})

    def group_admin(self, gid, action, **kw):
        body = {'id': gid, 'action': action}
        body.update(kw)
        return self.post('/api/atlas/group-admin', body) or {}

    def group_leave(self, gid, end=False):
        body = {'id': gid}
        if end:
            body['end'] = True
        return self.post('/api/atlas/group-leave', body)

    def upload_group_file(self, gid, sender, blob):
        boundary = '----comrad' + uuid.uuid4().hex
        parts = [(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n').encode('utf-8')
                 for k, v in (('group', gid), ('sender', sender))]
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                      f'filename="tx.bin"\r\nContent-Type: application/octet-stream\r\n\r\n').encode('utf-8'))
        parts.append(bytes(blob))
        parts.append(f'\r\n--{boundary}--\r\n'.encode('utf-8'))
        r = self._req('POST', '/api/collections/group_files/records', b''.join(parts),
                      headers={'Content-Type': f'multipart/form-data; boundary={boundary}'}, timeout=120)
        return (r or {}).get('id', '')

    def group_send(self, gid, gfile, kind, mode, seconds, keys):
        return self.post('/api/atlas/group-send', {'id': gid, 'gfile': gfile, 'kind': kind, 'mode': mode,
                                                   'seconds': seconds, 'keys': keys}) or {}

    def group_sent(self):
        """{'marks': bool, 'sends': [{grp, kind, created, heard, total}]} (2026-12-18)."""
        return self.get('/api/atlas/group-sent') or {}

    def group_inbox(self):
        return self.get('/api/atlas/group-inbox') or []

    def download_group(self, gfile, name, token):
        path = (f'/api/files/group_files/{urllib.parse.quote(gfile)}/'
                f'{urllib.parse.quote(name)}?token={urllib.parse.quote(token)}')
        return self._req('GET', path, raw=True, timeout=120)

    # ── INBOX settings on the server ──
    def prefs(self):
        return self.get('/api/atlas/prefs') or {}

    def set_prefs(self, **kw):
        return self.post('/api/atlas/prefs', kw) or {}
