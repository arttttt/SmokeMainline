#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build a release draft or publish an existing, locally verified draft."""
import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile

import component as pkg
from github_releases import GitHub

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / '.smoke/publish'
TITLES = {'system': 'SmokeMainline System', 'kernel': 'SmokeMainline Kernel', 'manager': 'MiPad Manager',
          'mesa': 'SmokeMesa', 'debian': 'SmokeMainline Debian', 'k0': 'SmokeMainline k0'}
SYNC = """set -euo pipefail
cd "$HOME/DATA/projects/SmokeMainline"
mkdir -p .smoke
exec 9>.smoke/publish.lock
flock -n 9 || { echo 'Another build is running' >&2; exit 1; }
sync_repo() (
    cd "$1"
    test "$(git branch --show-current)" = patches
    test -z "$(git status --porcelain)"
    git fetch --no-tags origin refs/heads/patches:refs/remotes/origin/patches >&2
    test "$(git rev-parse origin/patches)" = "$2"
    git merge --ff-only origin/patches >&2
    test "$(git rev-parse HEAD)" = "$2"
)
sync_repo . "$1"
if [[ $4 != - ]]; then sync_repo ../SmokeMesa "$4"; fi
shift
exec ./scripts/release-build.sh "$@"
"""


def require(ok, message):
    if not ok:
        raise ValueError(message)


def next_tag(kind, tags, today):
    first = pkg.prefix(kind) + today.strftime('%Y.%m.%d')
    numbers = [int(m[1] or 0) for t in tags
               if (m := re.fullmatch(re.escape(first) + r'(?:\.([1-9][0-9]*))?', t))]
    return f'{first}.{max(numbers) + 1}' if numbers else first


def git(path, *args):
    return subprocess.check_output(['git', '-C', path, *args], text=True,
                                   stdin=subprocess.DEVNULL).strip()


def revision(path):
    require(git(path, 'branch', '--show-current') == 'patches' and
            not git(path, 'status', '--porcelain'), f'Expected clean patches in {path.name}')
    head = git(path, 'rev-parse', 'HEAD')
    remote = git(path, 'ls-remote', '--exit-code', 'origin', 'refs/heads/patches')
    require(remote.split()[0] == head, f'{path.name} differs from GitHub patches')
    return head


def build(kind, tag, commits, manager, dest):
    version = pkg.calendar_version(kind, tag)
    args = [commits['SmokeMainline'], kind, version, commits.get('SmokeMesa', '-')]
    if manager:
        args += [manager['tag'], manager['sha256']]
    host = os.environ.get('SMOKE_BUILD_HOST', 'kernel-build')
    cmd = ['ssh', '-oBatchMode=yes', '--', host, 'bash -se -- ' + shlex.join(args)]
    with tempfile.TemporaryFile(dir=dest) as stream:
        subprocess.run(cmd, input=SYNC.encode(), stdout=stream, check=True)
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode='r:') as tar:
            for item in tar:
                name = item.name.removeprefix('./')
                require(item.isfile() and re.fullmatch('[a-zA-Z0-9_+.:~-]+', name)
                        and name not in ('.', '..'), 'Unexpected build output')
                with (dest / name).open('xb') as f:
                    shutil.copyfileobj(tar.extractfile(item), f)
    if kind in ('mesa', 'debian'):
        info = pkg.checked(dest, 'revision' if kind == 'mesa' else 'mesa-revision')
        require('patches ' + commits['SmokeMesa'] in info.read_text().splitlines(),
                'Unexpected Mesa revision')


def files(directory):
    return {p.name: {'size': p.stat().st_size, 'sha256': pkg.digest(p)}
            for p in sorted(directory.iterdir()) if p.is_file() and p.name != 'plan.json'}


def include_working_kernel(directory, key, sequence):
    import k0
    with tempfile.TemporaryDirectory(dir=directory.parent) as temp:
        stage = Path(temp) / 'stage'
        k0.stage(stage, key, sequence, directory)
        (stage / 'k0-working.bin').rename(directory / 'k0-working.bin')


def save(directory, plan):
    tmp = directory.parent / (plan['tag'] + '.tmp')
    tmp.write_text(json.dumps(plan, sort_keys=True) + '\n')
    tmp.replace(directory / 'plan.json')


def check_system_changes(previous, doc):
    old = pkg.system_packages(previous['packages'])
    new = pkg.system_packages(doc['packages'])
    require(old.keys() <= new.keys(), 'Retire packages explicitly with remove')
    for name in old:
        item, last = new[name], old[name]
        if 'remove' in (item['version'], last['version']):
            continue
        def number(part):
            return tuple(map(int, part['version'].split('.')))
        require(item == last or number(item) > number(last), f'Bump the changed package version: {name}')


def loader_inputs(folder):
    """Derive all route identities from signed files, never their names."""
    import k0
    require(folder and folder.is_dir(), 'Use --k0-dir with a directory of signed .k0 files')
    records = {}
    identity = None
    with tempfile.TemporaryDirectory() as work:
        tool = Path(work) / 'k0-catalog'
        flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'openssl'], text=True)
        subprocess.run(['c++', '-std=c++17', ROOT / 'scripts/k0_catalog.cpp',
                        '-o', tool, *shlex.split(flags), *k0.fdt_flags()], check=True)
        for path in sorted(folder.glob('*.k0')):
            result = subprocess.run([tool, pkg.PUBLIC, path], capture_output=True, text=True)
            require(result.returncode == 0, f'Invalid loader {path.name}: {result.stderr.strip()}')
            image, kernel, version, key, template, word, digest = result.stdout.split()
            tag = 'k0-' + version
            pkg.calendar_version('k0', tag)
            require(image not in records, 'Duplicate loader source')
            current = (tag, key, template, word)
            require(identity is None or current == identity, 'Mixed loader templates or APP keys')
            identity = current
            records[image] = (path, dict(kernel=kernel, key=key, size=path.stat().st_size, sha256=digest))
    require('loader' in records, 'Include one signed public k0 loader template')
    return tag, records


def package(directory, kind, tag, commits, current, peer, manager, changes, loaders=None):
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        source = Path(tmp)
        if kind != 'k0':
            build(kind, tag, commits, manager, source)
        if kind == 'debian':
            require(pkg.checked(source, 'recipe-commit').read_text().strip() == commits['SmokeMainline'],
                    'Unexpected installer revision')
            versions = {n: v for n, v, _ in (line.split('\t') for line in
                        pkg.checked(source, 'packages.tsv').read_text().splitlines())
                        if n in ('mipad-manager', 'smokemainline-kernel', 'mesa-libgallium', pkg.SYSTEM)}
            require(len(versions) == 4 and (not manager or versions['mipad-manager'] == manager['version']),
                    'Unexpected installer package versions')
            for name in (pkg.ARTIFACT[kind], 'INSTALL.md'):
                shutil.copyfile(pkg.checked(source, name), directory / name)
            sums = ''.join(f"{info['sha256']}  {name}\n" for name, info in files(directory).items())
            (directory / 'SHA256SUMS').write_text(sums)
            return versions
        args = argparse.Namespace(component=kind, source=source, output=source / 'signed', loaders=loaders,
                                  tag=tag, peer=peer, key=pkg.KEY, changes=changes,
                                  sequence=current['sequence'] + 1 if current else 1)
        out = pkg.prepare(args)
        for file in out.iterdir():
            file.rename(directory / file.name)
        doc = pkg.verify_catalog((directory / 'latest.json').read_bytes(), kind)
        if current:
            require(doc['version'] != current['version'], 'Package version is unchanged')
            if kind == 'system':
                check_system_changes(current, doc)
            if kind == 'mesa':
                def mesa_version(value):
                    match = re.fullmatch(r'(\d+)\.(\d+)\.(\d+)-0smoke(\d+)\.(\d+)', value)
                    require(match, 'Expected a SmokeMesa package version')
                    return tuple(map(int, match.groups()))
                require(mesa_version(doc['version']) > mesa_version(current['version']),
                        'Mesa version did not increase')
        return {kind: doc['version']}


def assets(release):
    return {a['name']: a for a in release['assets']}


def check_asset(asset, expected):
    require(asset['state'] == 'uploaded' and asset['size'] == expected['size'] and
            asset.get('digest') == 'sha256:' + expected['sha256'],
            f"Missing or mismatched GitHub digest for {asset['name']}")


def channel_info(api, kind):
    channel = api.channel(kind)
    if not channel:
        return None, None
    data = assets(channel)
    current = data.get('latest.json') or data.get('previous.json')
    if not current:
        require(not data or set(data) == {'next.json'}, 'Missing channel manifest')
        return channel, None
    return channel, pkg.verify_catalog(api.read_manifest(current), kind)


def validate_release(api, release, plan, partial=False):
    require(release['tag_name'] == plan['tag'] and
            release['target_commitish'] == plan['commit'] and not release['prerelease'] and
            release['id'] == plan['github_id'], 'GitHub release identity changed')
    if release['draft'] and plan.get('changes'):
        require(release['body'].replace('\r\n', '\n') == plan['notes'], 'GitHub draft notes changed')
    target = api.tag_target(plan['tag'])
    require(target == plan['commit'] or (release['draft'] and target is None),
            'Tag points to another commit')
    actual = assets(release)
    require(set(actual) <= set(plan['files']) and (partial or len(actual) == len(plan['files'])),
            'GitHub release file list changed')
    for name, a in actual.items():
        check_asset(a, plan['files'][name])


def upload_draft(api, directory, plan):
    require(files(directory) == plan['files'], 'Local release files changed')
    tag = plan['tag']
    if 'github_id' not in plan:
        r = next((r for r in api.releases() if r['tag_name'] == tag), None)
        if r:
            require(r['draft'] and r['body'] == plan['notes'], 'Tag already in use')
        else:
            require(not api.tag_target(tag), 'Tag already exists')
            r = api.create(tag_name=tag, target_commitish=plan['commit'], draft=True,
                           name=plan['title'], body=plan['notes'])
        plan.update(github_id=r['id'], url=r['html_url'])
        save(directory, plan)
    r = api.release(plan['github_id'])
    require(r['draft'], 'Release is public. Resume with publish ' + tag)
    # GitHub can leave a zero-byte starter after an interrupted binary upload.
    if plan['status'] == 'uploading':
        require(r['tag_name'] == tag and r['target_commitish'] == plan['commit'], 'Draft identity changed')
        for name, a in assets(r).items():
            if name in plan['files'] and a['state'] == 'starter' and a['size'] == 0:
                api.remove(a)
        r = api.release(plan['github_id'])
    validate_release(api, r, plan, partial=plan['status'] == 'uploading')
    for name in plan['files']:
        if name not in assets(r):
            check_asset(api.upload(r['id'], directory / name, name), plan['files'][name])
    validate_release(api, api.release(r['id']), plan)
    plan['status'] = 'draft'
    save(directory, plan)
    return plan


def check_peer(api, kind, peer):
    if peer == '*':
        return
    other = 'mesa' if kind == 'kernel' else 'kernel'
    _, counterpart = channel_info(api.other(other), other)
    require(counterpart and counterpart['version'] == peer,
            'A pinned peer must already be published on its channel')


def display_version(name, version):
    if name in ('kernel', 'smokemainline-kernel'):
        return version.partition('-smoke-')[0]
    if name in ('mesa', 'mesa-libgallium'):
        return version.partition('-0smoke')[0]
    return version


def release_title(kind, tag, versions):
    version = pkg.calendar_version(kind, tag) if kind == 'debian' else display_version(kind, versions[kind])
    return f'{TITLES[kind]} {version}'


def release_text(changes):
    # Other locales belong to MiPad Manager, never the public release page.
    lines = '\n'.join('- ' + item for item in changes['en'])
    require(not re.search(r'[\u0400-\u04ff]', lines), 'Use English for GitHub release notes')
    return "## What's new\n\n" + lines + '\n\n---\n\n'


def prepare(kind, api, peer='*', notes_file=None, interactive=False, k0_dir=None):
    require(not k0_dir or kind == 'k0', '--k0-dir applies only to k0')
    require(peer == '*' or (kind in ('kernel', 'mesa') and re.fullmatch(r'[A-Za-z0-9.+:~-]+', peer)),
            'Only kernel and Mesa accept a peer package version')
    for record in STATE.glob('*/plan.json'):
        plan = json.loads(record.read_text())
        if plan['component'] == kind and plan['status'] != 'published':
            if k0_dir:
                tag, inputs = loader_inputs(k0_dir)
                expected = {image + '.k0': r['sha256'] for image, (_, r) in inputs.items()}
                require(tag == plan['tag'] and expected == {
                    n: f['sha256'] for n, f in plan['files'].items() if n.endswith('.k0')
                }, 'Loader files differ from the saved draft')
            require(peer == plan.get('peer'), 'An unfinished release uses another peer')
            if notes_file:
                require(pkg.read_changes(plan['tag'], notes_file) == plan.get('changes'),
                        'Release notes differ from the saved draft')
            return upload_draft(api, record.parent, plan)
    if kind != 'debian':
        pkg.check_signer(pkg.KEY)
    commits = {'SmokeMainline': revision(ROOT)}
    if kind in ('mesa', 'debian'):
        commits['SmokeMesa'] = revision(ROOT.parent / 'SmokeMesa')
    commit = commits[api.repo.split('/')[-1]]
    tags = set()
    for r in api.releases():
        try:
            pkg.calendar_version(kind, r['tag_name'])
        except ValueError:
            continue
        require(not r['draft'], f"Resolve the existing draft {r['tag_name']} first")
        tags.add(r['tag_name'])
    today = datetime.now(timezone.utc).date()
    loaders = None
    if kind == 'k0':
        if interactive and not k0_dir:
            k0_dir = Path(input('Directory of signed .k0 files: ').strip()).expanduser()
        tag, loaders = loader_inputs(k0_dir)
        require(tag not in tags and not api.tag_target(tag), 'Loader version already published')
    else:
        tags.update(api.tags_today(next_tag(kind, (), today)))
        tag = next_tag(kind, tags, today)
    changes = pkg.read_changes(tag, notes_file, interactive)
    current = manager = None
    if kind == 'debian':
        _, manager = channel_info(api, 'manager')
    else:
        channel, current = channel_info(api, kind)
        if not channel:
            api.check_channel_creation()
        check_peer(api, kind, peer)
        if current:
            require(tag_key(kind, current['tag']) < tag_key(kind, tag), 'Release date moved backwards')
    with tempfile.TemporaryDirectory(dir=STATE) as tmp:
        directory = Path(tmp) / tag
        directory.mkdir()
        versions = package(directory, kind, tag, commits, current, peer, manager, changes, loaders)
        if kind == 'kernel' and peer == '*' and os.environ.get('K0_KEY'):
            doc = pkg.verify_catalog((directory / 'latest.json').read_bytes(), kind)
            include_working_kernel(directory, Path(os.environ['K0_KEY']), doc['sequence'])
        metadata = files(directory)
        require(all(0 < f['size'] < 2**31 for f in metadata.values()), 'Invalid GitHub asset size')
        notes = release_text(changes) + '\n'.join(
            f'- {n} `{display_version(n, v)}`' for n, v in versions.items())
        notes += '\n\n' + '\n'.join(f'- [{n} source](https://github.com/{pkg.OWNER}/{n}/tree/{sha})'
                                    for n, sha in commits.items())
        plan = dict(id=tag, component=kind, tag=tag, repo=api.repo, commit=commit, sources=commits,
                    title=release_title(kind, tag, versions),
                    versions=versions, peer=peer, files=metadata, notes=notes, changes=changes, status='uploading')
        if kind != 'debian':
            doc = pkg.verify_catalog((directory / 'latest.json').read_bytes(), kind)
            plan['sequence'] = doc['sequence']
        save(directory, plan)
        directory.rename(STATE / tag)
    return upload_draft(api, STATE / tag, plan)


def tag_key(kind, tag):
    return tuple(map(int, pkg.calendar_version(kind, tag).split('.')))


def check_order(api, plan):
    kind = plan['component']
    channel, current = channel_info(api, kind)
    if not channel:
        api.check_channel_creation()
    if not current:
        require(plan['sequence'] == 1, 'Expected an existing channel manifest')
    if current and current['tag'] == plan['tag']:
        require(current['sequence'] == plan['sequence'] and
                current['sha256'] == plan['files'][pkg.ARTIFACT[kind]]['sha256'],
                'This channel already points to a different build')
    elif current:
        require(current['sequence'] < plan['sequence'] and
                tag_key(kind, current['tag']) < tag_key(kind, plan['tag']),
                'A newer release is already active')
    return channel, current


def promote(api, directory, plan):
    """Stage before rotating names. Keep the last signed file through interruptions."""
    kind = plan['component']
    channel, current = check_order(api, plan)
    if not channel:
        channel = api.create(tag_name=kind + '-channel', name=TITLES[kind] + ' updates',
                             target_commitish=plan['commit'], prerelease=True, make_latest='false',
                             body='Signed update metadata for MiPad Manager.')
    require(not channel.get('immutable'), 'Cannot update immutable channel')
    catalog = directory / 'latest.json'
    expected = plan['files']['latest.json']
    data = assets(channel)
    if not current or current['tag'] != plan['tag'] or 'latest.json' not in data:
        if 'next.json' in data and data['next.json']['state'] == 'starter' and not data['next.json']['size']:
            api.remove(data.pop('next.json'))
        if 'next.json' in data:
            check_asset(data['next.json'], expected)
        else:
            data['next.json'] = api.upload(channel['id'], catalog, 'next.json')
            check_asset(data['next.json'], expected)
        try:
            if 'latest.json' in data:
                require('previous.json' not in data, 'Unfinished channel rotation')
                api.rename(data['latest.json'], 'previous.json')
            api.rename(data['next.json'], 'latest.json')
        except Exception:
            # The rename may have succeeded even if its response was lost.
            live = assets(api.release(channel['id']))
            if 'latest.json' not in live and 'previous.json' in live:
                api.rename(live['previous.json'], 'latest.json')
            raise
    live = assets(api.release(channel['id']))
    check_asset(live['latest.json'], expected)
    api.download(pkg.asset_url(kind, kind + '-channel', 'latest.json'), expected)
    if 'previous.json' in live:
        api.remove(live['previous.json'])


def publish(plan, api):
    directory = STATE / plan['tag']
    kind = plan['component']
    require(plan['status'] in ('draft', 'published') and api.repo == plan['repo'],
            'Finish preparing the draft first')
    require(files(directory) == plan['files'], 'Local release files changed')
    remote = api.release(plan['github_id'])
    validate_release(api, remote, plan)
    if plan['status'] == 'published':
        require(not remote['draft'], 'Release is no longer public')
        return plan
    if kind != 'debian':
        doc = pkg.verify_catalog((directory / 'latest.json').read_bytes(), kind)
        require(doc['tag'] == plan['tag'] and doc['sequence'] == plan['sequence'] and
                doc['sha256'] == plan['files'][pkg.ARTIFACT[kind]]['sha256'],
                'Wrong signed manifest')
        if kind == 'k0':
            index = json.loads((directory / 'k0.json').read_text())
            expected = {image + '.k0': {k: record[k] for k in ('sha256', 'size')}
                        for image, record in index.items()}
            require(expected and expected == {n: v for n, v in plan['files'].items() if n.endswith('.k0')},
                    'Loader files differ from signed index')
        if kind == 'system':
            for name, item in pkg.system_packages(doc['packages']).items():
                if item['version'] != 'remove':
                    require(plan['files'][name + '.deb'] == {k: item[k] for k in ('sha256', 'size')},
                            'Package differs from signed system manifest')
        check_order(api, plan)
        if remote['draft']:
            check_peer(api, kind, doc['peer'])
    if remote['draft']:
        remote = api.commit(remote['id'], kind in ('debian', 'mesa'))
    require(not remote['draft'], 'Release is still a draft')
    validate_release(api, remote, plan)
    for name, metadata in plan['files'].items():
        api.download(pkg.asset_url(kind, plan['tag'], name), metadata)
    if kind != 'debian':
        promote(api, directory, plan)
    plan.update(status='published', url=remote['html_url'])
    save(directory, plan)
    return plan


def run(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', nargs='?', choices=['prepare', 'publish', *TITLES])
    parser.add_argument('target', nargs='?', help='Component to prepare or release ID to publish')
    parser.add_argument('--peer', default='*', help='Required version of the other graphics component')
    parser.add_argument('--notes', type=Path, help='JSON release notes in English and Russian')
    parser.add_argument('--k0-dir', type=Path, help='Directory of signed public .k0 files')
    args = parser.parse_args(argv)
    token = os.environ.pop('SMOKE_GITHUB_TOKEN', '') or os.environ.get('GITHUB_TOKEN', '')
    os.environ.pop('GITHUB_TOKEN', None)
    os.environ['GIT_TERMINAL_PROMPT'] = '0'
    interactive = args.action not in ('prepare', 'publish')
    if interactive:
        require(sys.stdin.isatty() and not args.target, 'Use prepare <component> or publish <release-id>')
        kind = args.action or input('Release (kernel, mesa, system, manager, k0, debian): ').strip()
    elif args.action == 'prepare':
        kind = args.target
    else:
        require(not args.notes and not args.k0_dir, 'Supply release inputs during prepare')
        require(args.peer == '*' and args.target and re.fullmatch('[a-z0-9.-]+', args.target)
                and args.target not in ('.', '..'), 'Expected the release ID from prepare')
        plan = json.loads((STATE / args.target / 'plan.json').read_text())
        kind = plan['component']
        require(plan['tag'] == args.target, 'Release ID mismatch')
        pkg.calendar_version(kind, args.target)
    require(kind in TITLES, 'Choose kernel, mesa, system, manager, k0 or debian')
    api = GitHub(kind, token)
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == 'publish':
            return publish(plan, api)
        plan = prepare(kind, api, args.peer, args.notes, interactive, args.k0_dir)
        if interactive:
            print(plan['title'], plan['commit'], plan['url'], plan['notes'], sep='\n')
            for name, info in plan['files'].items():
                print(name, info['sha256'])
            if input('Publish this draft? [y/N] ').strip().lower() in ('y', 'yes'):
                return publish(plan, api)
        return plan


if __name__ == '__main__':
    os.umask(0o077)
    try:
        print(json.dumps(run(sys.argv[1:])))
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        print(json.dumps({'error': str(exc)}), file=sys.stderr)
        sys.exit(1)
