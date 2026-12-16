# SPDX-License-Identifier: GPL-2.0-only
"""GitHub Releases transport. Public downloads never carry API credentials."""
import hashlib
import http.client
import json
import os
import subprocess
from pathlib import Path
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, build_opener

import component


def from_git(kind):
    """Ask the configured Git helper for this repository without opening a login prompt."""
    repo = component.repository(kind)
    path = Path(__file__).resolve().parents[1]
    if kind == 'mesa':
        path = path.parent / 'SmokeMesa'
    url = 'https://github.com/' + repo
    cmd = ['git', '-C', str(path)]
    origin = subprocess.check_output(cmd + ['remote', 'get-url', 'origin'], text=True).strip()
    if origin.removesuffix('.git') != url:
        raise ValueError(f'Expected the HTTPS remote for {repo}')
    result = subprocess.run(cmd + ['credential', 'fill'], input=f'url={origin}\n\n',
                            capture_output=True, text=True,
                            env=dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never'))
    if result.returncode:
        return ''
    fields = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
    return fields.get('password', '') if fields.get('host') == 'github.com' else ''


class HTTPSOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith('https://'):
            raise ValueError('Refusing non-HTTPS release redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class GitHub:
    def __init__(self, kind, token):
        token = token or from_git(kind)
        if not token:
            raise ValueError('Use GitHub HTTPS login for this checkout or set SMOKE_GITHUB_TOKEN')
        self.kind = kind
        self.repo = component.repository(kind)
        self._token = token

    def other(self, kind):
        return GitHub(kind, self._token)

    def request(self, method, path, body=None, *, missing=False, binary=False):
        upload = isinstance(body, Path)
        host = 'uploads.github.com' if upload else 'api.github.com'
        headers = {'User-Agent': 'SmokeMainline-publisher',
                   'Authorization': 'Bearer ' + self._token,
                   'Accept': 'application/octet-stream' if binary else 'application/vnd.github+json'}
        conn = http.client.HTTPSConnection(host, timeout=600)
        stream = None
        try:
            if upload:
                headers['Content-Type'] = 'application/octet-stream'
                headers['Content-Length'] = str(body.stat().st_size)
                stream = body.open('rb')
                body = stream
            elif body is not None:
                headers['Content-Type'] = 'application/json'
                body = json.dumps(body).encode()
            conn.request(method, f'/repos/{self.repo}{path}', body, headers)
            r = conn.getresponse()
            if r.status == 404 and missing:
                return None
            if r.status == 302 and binary:
                return self.download(r.getheader('Location'))
            if not 200 <= r.status < 300:
                raise RuntimeError(f'GitHub {method} {path}: HTTP {r.status}')
            if binary:
                return r.read(8192)
            return json.loads(r.read()) if r.status != 204 else None
        finally:
            if stream:
                stream.close()
            conn.close()

    def releases(self):
        page = 1
        while True:
            batch = self.request('GET', f'/releases?per_page=100&page={page}')
            yield from batch
            if len(batch) < 100:
                return
            page += 1

    def tags_today(self, first):
        refs = self.request('GET', '/git/matching-refs/tags/' + quote(first, safe=''))
        return [r['ref'].removeprefix('refs/tags/') for r in refs]

    def tag_target(self, tag):
        ref = self.request('GET', '/git/ref/tags/' + quote(tag, safe=''), missing=True)
        return ref['object']['sha'] if ref else None

    def release(self, release_id):
        return self.request('GET', f'/releases/{int(release_id)}')

    def create(self, **fields):
        return self.request('POST', '/releases', fields)

    def commit(self, release_id, latest):
        return self.request('PATCH', f'/releases/{int(release_id)}',
                            {'draft': False, 'make_latest': 'true' if latest else 'false'})

    def upload(self, release_id, file, name):
        return self.request('POST', f'/releases/{int(release_id)}/assets?name={quote(name)}', file)

    def rename(self, asset, name):
        return self.request('PATCH', f'/releases/assets/{int(asset["id"])}', {'name': name})

    def remove(self, asset):
        self.request('DELETE', f'/releases/assets/{int(asset["id"])}')

    def read_manifest(self, asset):
        if not 0 < asset['size'] < 8192:
            raise ValueError('Invalid manifest length')
        return self.request('GET', f'/releases/assets/{int(asset["id"])}', binary=True)

    def channel(self, kind):
        tag = kind + '-channel'
        r = self.request('GET', '/releases/tags/' + tag, missing=True)
        if r and (r.get('immutable') or not r['prerelease'] or r['draft']):
            raise RuntimeError(f'{tag} must be a mutable channel prerelease')
        return r

    def check_channel_creation(self):
        # A GitHub immutable release cannot have a replaceable latest.json.
        info = self.request('GET', '')
        if not info.get('permissions', {}).get('admin'):
            raise RuntimeError('Have the repo admin create the mutable channel prerelease first')
        state = self.request('GET', '/immutable-releases', missing=True)
        if state is not None and state.get('enabled') is not False:
            raise RuntimeError('Cannot create a mutable channel in an immutable repository')

    @staticmethod
    def download(url, expected=None):
        if not url.startswith('https://'):
            raise ValueError('Expected HTTPS release URL')
        with build_opener(HTTPSOnly()).open(url, timeout=180) as r:
            if expected is None:
                return r.read(8192)
            h = hashlib.sha256()
            size = 0
            while chunk := r.read(1024 * 1024):
                size += len(chunk)
                if size > expected['size']:
                    raise ValueError('Release download exceeds declared size')
                h.update(chunk)
            if h.hexdigest() != expected['sha256'] or size != expected['size']:
                raise ValueError('Public download does not match local file')
