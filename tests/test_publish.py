# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the actual signing and publishing paths without a network or a device."""
import contextlib
import copy
from datetime import date
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import component as pkg
import publish
from github_releases import GitHub


def manager_deb(version, name="mipad-manager"):
    # Small ar fixture using the same metadata format as our armhf build.
    source = 'smokemainline-system' if name.startswith('smokemainline-system') else name
    data = f'Package: {name}\nSource: {source}\nVersion: {version}\nArchitecture: armhf\n'.encode()
    control = io.BytesIO()
    with tarfile.open(fileobj=control, mode='w:xz') as ar:
        entry = tarfile.TarInfo('./control')
        entry.size = len(data)
        ar.addfile(entry, io.BytesIO(data))
    result = b'!<arch>\n'
    for name, blob in [('debian-binary', b'2.0\n'), ('control.tar.xz', control.getvalue())]:
        result += f'{name:<48}{len(blob):<10}'.encode() + b'\x60\n' + blob + b'\n' * (len(blob) % 2)
    return result


class FakeGitHub:
    repo = 'arttttt/SmokeMainline'

    def __init__(self):
        self.items = {}
        self.blobs = {}
        self.promotions = 0

    def releases(self):
        return list(self.items.values())

    def release(self, rid):
        return copy.deepcopy(self.items[rid])

    def tags_today(self, first):
        return []

    def tag_target(self, tag):
        return next((r['target_commitish'] for r in self.items.values()
                     if r['tag_name'] == tag and not r['draft']), None)

    def channel(self, kind):
        return next((self.release(r['id']) for r in self.items.values()
                     if r['tag_name'] == kind + '-channel'), None)

    def check_channel_creation(self):
        pass

    def create(self, **fields):
        rid = len(self.items) + 1
        self.items[rid] = dict({'draft': False, 'prerelease': False}, **fields)
        self.items[rid].update(id=rid, assets=[], html_url='https://example.invalid/release')
        return self.release(rid)

    def commit(self, rid, latest):
        self.promotions += 1
        self.items[rid].update(draft=False, latest=latest)
        return self.release(rid)

    def upload(self, rid, file, name):
        aid = len(self.blobs) + 1
        self.blobs[aid] = file.read_bytes()
        asset = dict(id=aid, name=name, state='uploaded', size=file.stat().st_size,
                     digest='sha256:' + pkg.digest(file))
        self.items[rid]['assets'].append(asset)
        return asset.copy()

    def rename(self, asset, name):
        for r in self.items.values():
            for a in r['assets']:
                if a['id'] == asset['id']:
                    a['name'] = name
                    return a.copy()
        raise KeyError(name)

    def remove(self, asset):
        for r in self.items.values():
            r['assets'] = [a for a in r['assets'] if a['id'] != asset['id']]

    def read_manifest(self, asset):
        return self.blobs[asset['id']]

    def download(self, url, expected):
        _, tag, name = url.rsplit('/', 2)
        r, = [r for r in self.items.values() if r['tag_name'] == tag and not r['draft']]
        publish.check_asset(publish.assets(r)[name], expected)


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        key, pub = root / 'key', root / 'pub'
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'ed25519', '-out', key], check=True)
        subprocess.run(['openssl', 'pkey', '-in', key, '-pubout', '-out', pub], check=True)
        self.api = FakeGitHub()
        self.notes = root / "notes.json"
        self.notes.write_text(json.dumps({"en": ["Version details"], "ru": ["Localized details"]}))
        read = pkg.read_changes
        self.enterContext(patch.object(pkg, "read_changes", lambda tag, path=None, interactive=False: read(tag, path or self.notes, interactive)))
        self.builds = 0
        for obj, name, value in [(pkg, 'KEY', key), (pkg, 'PUBLIC', pub),
                                 (publish, 'STATE', root), (publish, 'build', self.build),
                                 (publish, 'GitHub', lambda kind, token: self.api),
                                 (publish, 'revision', lambda path: 'a' * 40)]:
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.enterContext(patch.dict(os.environ))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def build(self, kind, tag, commits, manager, dest):
        self.builds += 1
        if kind == 'manager':
            (dest / 'mipad-manager.deb').write_bytes(manager_deb(pkg.calendar_version(kind, tag)))
        elif kind == 'system':
            version = pkg.calendar_version(kind, tag)
            names = [pkg.SYSTEM, pkg.SYSTEM + '-usb-charge']
            (dest / 'packages').write_text(''.join(f'{name} {version}\n' for name in names))
            for name in names:
                (dest / (name + '.deb')).write_bytes(manager_deb(version, name))
        elif kind == 'debian':
            (dest / 'SmokeMainline-mocha.zip').write_bytes(b'installer')
            (dest / 'INSTALL.md').write_text('guide')
            (dest / 'recipe-commit').write_text(commits['SmokeMainline'])
            (dest / 'mesa-revision').write_text('patches ' + commits['SmokeMesa'])
            (dest / 'packages.tsv').write_text('mipad-manager\t2026.01.01\tmanager\n'
                    'smokemainline-system\t2026.01.01\tsmokemainline-system\n'
                    'smokemainline-kernel\t7.3.9-smoke-aaa\tkernel\nmesa-libgallium\t26.3.2\tmesa\n')
        else:
            raise AssertionError(kind)
        (dest / 'SHA256SUMS').write_text(''.join(f'{pkg.digest(p)}  {p.name}\n' for p in dest.iterdir()))

    def test_component_titles_keep_package_ids_out_of_public_versions(self):
        mesa = '26.3.2-0smoke1797368668.1797290217'
        kernel = '7.3.9-smoke-d5d7db6e0264'
        self.assertEqual(publish.release_title('mesa', '2026.12.16', {'mesa': mesa}), 'SmokeMesa 26.3.2')
        self.assertEqual(publish.release_title('kernel', 'kernel-2026.12.16', {'kernel': kernel}),
                         'SmokeMainline Kernel 7.3.9')
        self.assertEqual(publish.display_version('mesa-libgallium', mesa), '26.3.2')
        self.assertEqual(publish.display_version('smokemainline-kernel', kernel), '7.3.9')
        self.assertEqual(publish.display_version('manager', '2026.12.16.3'), '2026.12.16.3')

    def test_notes_are_signed_and_shown_in_github(self):
        plan = publish.run(['prepare', 'manager', '--notes', str(self.notes)])
        expected = json.loads(self.notes.read_text())
        data = (publish.STATE / plan['id'] / 'latest.json').read_bytes()
        doc = pkg.verify_catalog(data, 'manager')
        self.assertEqual(doc['changes'], expected)
        self.assertIn(expected['en'][0], self.api.items[1]['body'])
        self.assertNotIn(expected['ru'][0], self.api.items[1]['body'])
        with self.assertRaises(ValueError):
            publish.release_text({'en': ['\u0422\u0435\u0441\u0442']})
        with self.assertRaises(subprocess.CalledProcessError):
            pkg.verify_catalog(data.replace(b'Version details', b'Changed details'), 'manager')
        self.api.items[1]['body'] = 'edited outside publisher'
        with self.assertRaisesRegex(ValueError, 'notes changed'):
            publish.run(['publish', plan['id']])
        self.assertEqual(self.api.promotions, 0)

    def test_bad_notes_stop_before_build(self):
        for notes in [{}, {'ru': ['a'], 'en': []}, {'ru': ['x' * 5100], 'en': ['x']},
                      {'ru': ['a'], 'en': ['  ']}, {'ru': ['a'], 'en': 'b'}]:
            self.notes.write_text(json.dumps(notes))
            with self.assertRaises(ValueError):
                publish.run(['prepare', 'manager'])
        self.assertEqual(self.builds, 0)

    def test_k0_public_channel(self):
        import struct
        import zipfile
        from hashlib import sha256
        import test_k0
        import k0_install
        import k0_loader

        folder = self.notes.parent / 'loaders'
        folder.mkdir()
        f = test_k0.Staging()
        f.setUp()
        try:
            public = subprocess.check_output(['openssl', 'pkey', '-in', f.key, '-pubout',
                                              '-outform', 'DER'])[-32:]
            pub = f.root / 'public.raw'
            pub.write_bytes(public)
            template = struct.pack('<I28x', 64) + public
            loader = f.root / 'k0.zip'
            with zipfile.ZipFile(loader, 'w') as archive:
                archive.writestr('k0.template', template)
                archive.writestr('k0.json', json.dumps(dict(
                    board='mocha', target='armv7a-none-eabi', version='2026.12.21.1',
                    features=['firmware', 'mocha', 'handoff', 'split', 'verify', 'ext4'],
                    size=64, size_word=0, sha256=sha256(template).hexdigest(), max_payload=65536,
                    boot_report=k0_install.k0_lnx.REPORT)))
            digest = pkg.digest(loader)
            source = f.source(1)
            with zipfile.ZipFile(source / 'kernel.zip') as archive:
                image = sha256(archive.read('boot.img')).hexdigest()
            k0_install.build(source, loader, digest, f.key, pkg.KEY, folder / 'first.k0')
            k0_loader.build(loader, digest, pub, pkg.KEY, folder / 'update.k0')
        finally:
            f.doCleanups()
        prepare = ['prepare', 'k0', '--k0-dir', str(folder)]
        duplicate = folder / 'duplicate.k0'
        duplicate.write_bytes((folder / 'first.k0').read_bytes())
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            publish.run(prepare)
        duplicate.write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError, 'Invalid loader'):
            publish.run(prepare)
        duplicate.unlink()
        plan = publish.run(prepare)
        self.assertEqual(plan['id'], 'k0-2026.12.21.1')
        self.assertEqual(plan, publish.run(['prepare', 'k0']))
        directory = publish.STATE / plan['id']
        index = json.loads((directory / 'k0.json').read_text())
        self.assertEqual(set(index), {'loader', image})
        for name in index:
            self.assertEqual(pkg.digest(directory / (name + '.k0')), index[name]['sha256'])
        self.assertEqual(publish.run(['publish', plan['id']])['status'], 'published')
        _, doc = publish.channel_info(self.api, 'k0')
        self.assertEqual(doc['sha256'], pkg.digest(directory / 'k0.json'))
        self.assertEqual(doc['version'], '2026.12.21.1')
        self.assertIn('/SmokeMainline/releases/download/', doc['url'])
        self.assertEqual(self.builds, 0)

    def test_calendar(self):
        tags = ['manager-2026.01.02.9', 'manager-2026.01.02.10', '2026.01.02', 'kernel-channel']
        for k, expected in [('manager', 'manager-2026.01.02.11'), ('kernel', 'kernel-2026.01.02'),
                            ('mesa', '2026.01.02.1'), ('debian', 'debian-2026.01.02')]:
            self.assertEqual(publish.next_tag(k, tags, date(2026, 1, 2)), expected)
        for tag in ['kernel-2026.01.02', 'manager-2026.1.1', 'manager-2026.02.29',
                    'manager-2026.01.01.0', 'manager-2026.01.01-dev']:
            with self.assertRaises(ValueError):
                pkg.calendar_version('manager', tag)

    def test_interactive_decline_then_agent_publish(self):
        with patch.object(sys.stdin, 'isatty', return_value=True), patch('builtins.input', return_value='n'):
            draft = publish.run(['manager'])
        self.assertEqual(self.api.promotions, 0)
        self.assertIsNone(self.api.channel('manager'))
        self.assertEqual(draft, publish.run(['prepare', 'manager']))
        for _ in range(2):
            self.assertEqual(publish.run(['publish', draft['id']])['status'], 'published')
        self.assertEqual((self.api.promotions, self.builds), (1, 1))
        self.assertFalse(self.api.items[1]['latest'])
        _, doc = publish.channel_info(self.api, 'manager')
        self.assertEqual(doc['tag'], draft['id'])
        self.assertEqual(doc['version'], draft['versions']['manager'])

    def test_system_channel_and_managed_packages(self):
        plan = publish.run(['prepare', 'system'])
        name = 'smokemainline-system-usb-charge'
        self.assertEqual(set(plan['files']), {'smokemainline-system.deb', name + '.deb', 'latest.json'})
        publish.run(['publish', plan['id']])
        _, doc = publish.channel_info(self.api, 'system')
        self.assertIsNone(self.api.channel('manager'))
        item, = doc['packages']
        self.assertEqual(item['sha256'], plan['files'][name + '.deb']['sha256'])
        for bad in ([], [item, item], [dict(item, name='libc6')], [dict(item, sha256='a'*64)]):
            with self.assertRaises(ValueError):
                publish.check_system_changes(doc, {'packages': bad})
        publish.check_system_changes(doc, {'packages': [{'name': name, 'version': 'remove'}]})
        publish.check_system_changes(doc, {'packages': [dict(item, version='2099.01.01')]})

    def test_installer_is_independent(self):
        draft = publish.run(['prepare', 'debian'])
        self.assertEqual(set(draft['files']), {'SmokeMainline-mocha.zip', 'INSTALL.md', 'SHA256SUMS'})
        publish.run(['publish', draft['id']])
        self.assertEqual(len(self.api.items), 1)
        self.assertTrue(self.api.items[1]['latest'])

    def test_changes_stop_publication(self):
        draft = publish.run(['prepare', 'manager'])
        remote = self.api.items[1]
        for field in ('tag_name', 'target_commitish'):
            with patch.dict(remote, {field: 'other'}), self.assertRaises(ValueError):
                publish.run(['publish', draft['id']])
        with patch.dict(remote['assets'][0], digest='other'), self.assertRaises(ValueError):
            publish.run(['publish', draft['id']])
        path = publish.STATE / draft['id'] / 'latest.json'
        path.write_text(path.read_text().replace('mocha', 'other'))
        with self.assertRaises(subprocess.CalledProcessError):
            pkg.verify_catalog(path.read_bytes(), 'manager')
        with self.assertRaises(ValueError):
            publish.run(['publish', draft['id']])
        self.assertEqual(self.api.promotions, 0)

    def test_retry_after_upload_and_publication(self):
        with patch.object(self.api, 'upload', side_effect=OSError), self.assertRaises(OSError):
            publish.run(['prepare', 'manager'])
        draft = publish.run(['prepare', 'manager'])
        with patch.object(self.api, 'download', side_effect=OSError), self.assertRaises(OSError):
            publish.run(['publish', draft['id']])
        self.assertIsNone(self.api.channel('manager'))
        publish.run(['publish', draft['id']])
        self.assertEqual((self.api.promotions, self.builds), (1, 1))

    def test_restore_and_retry_channel(self):
        first = publish.run(['prepare', 'manager'])
        publish.run(['publish', first['id']])
        second = publish.run(['prepare', 'manager'])
        self.assertEqual(second['sequence'], 2)
        rename = self.api.rename

        def fail(asset, name):
            if asset['name'] == 'next.json':
                raise OSError('rename failed')
            return rename(asset, name)

        with patch.object(self.api, 'rename', fail), self.assertRaises(OSError):
            publish.run(['publish', second['id']])
        self.assertEqual(publish.channel_info(self.api, 'manager')[1]['tag'], first['id'])
        publish.run(['publish', second['id']])
        self.assertEqual(publish.channel_info(self.api, 'manager')[1]['tag'], second['id'])
        with self.assertRaises(ValueError):
            publish.check_order(self.api, first)
        self.assertEqual(self.api.promotions, 2)


    def test_bad_namespace_or_tag_is_rejected(self):
        plan = publish.run(['prepare', 'manager'])
        blob = (publish.STATE / plan['id'] / 'latest.json').read_bytes()
        with self.assertRaises(ValueError):
            pkg.verify_catalog(blob, 'kernel')
        with self.assertRaises(ValueError):
            publish.run(['publish', '../' + plan['id']])

    def test_resume_after_lost_create_response(self):
        create = self.api.create

        def disconnect(**fields):
            create(**fields)
            raise OSError('lost reply')

        with patch.object(self.api, 'create', disconnect), self.assertRaises(OSError):
            publish.run(['prepare', 'manager'])
        draft = publish.run(['prepare', 'manager'])
        self.assertEqual(self.builds, 1)
        self.assertEqual(len(self.api.items), 1)
        self.assertEqual(draft['github_id'], 1)

    def test_new_channel_fails_closed_on_immutable_repository(self):
        api = GitHub('manager', 'fixture')
        with patch.object(api, 'request', side_effect=[{'permissions': {'admin': True}}, {'enabled': True}]):
            with self.assertRaisesRegex(RuntimeError, 'immutable'):
                api.check_channel_creation()
        with patch.object(api, 'request', return_value={'immutable': True}):
            with self.assertRaisesRegex(RuntimeError, 'mutable'):
                api.channel('manager')

    def test_mutable_repo_responses(self):
        api = GitHub('manager', 'fixture')
        for disabled in (None, {'enabled': False, 'enforced_by_owner': False}):
            with patch.object(api, 'request', side_effect=[{'permissions': {'admin': True}}, disabled]):
                api.check_channel_creation()

    def test_git_fallback_only_for_the_expected_remote(self):
        with patch('github_releases.subprocess.check_output', return_value='https://example.invalid/repo'), \
                patch('github_releases.subprocess.run') as helper:
            with self.assertRaisesRegex(ValueError, 'HTTPS remote'):
                GitHub('manager', '')
            helper.assert_not_called()

    def test_same_day_is_separate_for_each_kind(self):
        self.api.tags_today = lambda first: [first + '.8', first + '.10', 'kernel-channel']
        draft = publish.run(['prepare', 'manager'])
        self.assertTrue(draft['tag'].endswith('.11'))
        self.assertEqual(draft['sequence'], 1)

    def test_dependency_must_already_be_available(self):
        for kind, other in [('kernel', 'mesa'), ('mesa', 'kernel')]:
            api = GitHub(kind, 'test')
            with patch.object(publish, 'channel_info') as channel:
                publish.check_peer(api, kind, '*')
                channel.assert_not_called()
                for current in [None, {'version': '2'}]:
                    channel.return_value = None, current
                    with self.assertRaisesRegex(ValueError, 'already be published'):
                        publish.check_peer(api, kind, '3')
                channel.return_value = None, {'version': '3'}
                publish.check_peer(api, kind, '3')
                counterpart, component = channel.call_args.args
                self.assertEqual((counterpart.repo, component), (pkg.repository(other), other))

    def test_starter_upload_can_retry(self):
        with patch.object(self.api, 'upload', side_effect=OSError), self.assertRaises(OSError):
            publish.run(['prepare', 'manager'])
        self.api.items[1]['assets'].append(dict(name='latest.json', state='starter', size=0, id=90))
        draft = publish.run(['prepare', 'manager'])
        self.assertEqual(draft['status'], 'draft')
        self.assertEqual(len(self.api.items[1]['assets']), 2)

    def test_http_upload_streams_only_to_github(self):
        api = GitHub('kernel', 'fixture')
        file = publish.STATE / 'kernel.zip'
        file.write_bytes(b'payload')
        with patch('github_releases.http.client.HTTPSConnection') as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 201
            response.read.return_value = b'{"id": 12}'
            self.assertEqual(api.upload(3, file, file.name), {'id': 12})
            conn.assert_called_once_with('uploads.github.com', timeout=600)
            method, path, stream, headers = conn.return_value.request.call_args.args
            self.assertEqual(method, 'POST')
            self.assertEqual(path, '/repos/arttttt/SmokeMainline/releases/3/assets?name=kernel.zip')
            self.assertTrue(stream.closed)
            self.assertEqual(headers['Content-Length'], '7')
            self.assertEqual(headers['Authorization'], 'Bearer fixture')
