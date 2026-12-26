"""Blind ffd inputs, Python 3.12+. Without arguments, list the plan without fetching.

After freezing the candidate, run "python3 -B prepare.py fetch", then "build"
and "verify" in place of "fetch". Keep archives and archives.lock.json for
verification. The initial build fetches the tracked Zephyr ignore files from Git. Never execute source code from these archives.

Use only the unmodified bench/dropin/bench_normalized.py with --split held
--only ffd --corpus-root <this-directory>/<name> --locale C --warmups 2
--rounds 6, --threads 1 or --threads 4 --parallel-only, matched --candidate-dir
and --blood-dir, and a fresh --out for each run. Require test_ffd.py first.
Keep all four roots and all comparisons, including no matches and exclusions.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile

BASE = Path(__file__).resolve().parent
PINS = json.loads((BASE / 'sources.json').read_text())
LOCK = BASE / 'archives.lock.json'
ARCHIVES = BASE / 'archives'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(path):
    with path.open('rb') as fh:
        return hashlib.file_digest(fh, 'sha256').hexdigest()


def save(path, value):
    with path.open('x') as out:
        json.dump(value, out, indent=2, sort_keys=True)
        out.write('\n')


def sources(fetch):
    pinned = json.loads(LOCK.read_text()) if LOCK.exists() else None
    require(fetch or pinned, 'fetch and retain the archive lock first')
    result = {}
    if fetch:
        ARCHIVES.mkdir(exist_ok=True)
    for name, pin in PINS.items():
        url = f"https://codeload.github.com/{pin['repo']}/tar.gz/{pin['commit']}"
        path = ARCHIVES / f'{name}.tar.gz'
        if fetch and not path.exists():
            with tempfile.TemporaryDirectory(dir=ARCHIVES) as scratch:
                partial = Path(scratch) / path.name
                subprocess.run(['curl', '-q', '--proto', '=https', '-fsSL', '--retry', '2',
                                '--max-time', '900', '-o', partial, url], check=True)
                if pinned:
                    require(sha(partial) == pinned[name]['sha256'], f'{name}: archive changed')
                partial.rename(path)
        require(path.is_file() and not path.is_symlink(), f'missing regular archive {path}')
        result[name] = dict(pin, url=url, bytes=path.stat().st_size, sha256=sha(path))
    if pinned is not None:
        require(pinned == result, 'source or archive changed')
    else:
        save(LOCK, result)
    return result


def restore_ignores(root, pin):
    """Zephyr excludes all eight tracked .gitignore files from its archive."""
    with tempfile.TemporaryDirectory(dir=BASE) as checkout:
        def git(*args):
            return subprocess.check_output(['git', *args], cwd=checkout)
        git('init', '-q')
        git('remote', 'add', 'origin', 'https://github.com/zephyrproject-rtos/zephyr.git')
        git('fetch', '-q', '--no-tags', '--depth=1', '--filter=blob:none', 'origin', pin['commit'])
        require(git('rev-parse', 'FETCH_HEAD^{tree}').strip().decode() == pin['git_tree'], 'tree revision')
        records = {}
        for entry in git('ls-tree', '-r', '-z', 'FETCH_HEAD').split(b'\0'):
            if not entry:
                continue
            meta, rel = entry.split(b'\t', 1)
            p = Path(rel.decode())
            if p.name != '.gitignore':
                continue
            require(meta.startswith(b'100644 blob ') and not p.is_absolute() and '..' not in p.parts, 'ignore file')
            blob = meta.split()[-1].decode()
            data = git('cat-file', 'blob', blob)
            target = root / p
            require(target.resolve().is_relative_to(root.resolve()), 'ignore path')
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as f:
                f.write(data)
            records[str(p)] = blob
        require(len(records) == 8, 'missing tracked ignores')
        return records


def extract(tree, archive, pin):
    root = pin['repo'].split('/')[1] + '-' + pin['commit']
    files, links, aliases = 0, {}, []
    with tarfile.open(archive, 'r|gz') as src:
        for entry in src:
            path = Path(entry.name)
            require(path.parts[:1] == (root,) and '..' not in path.parts, entry.name)
            require(entry.isdir() or entry.isreg() or entry.issym(), entry.name)
            if not entry.isdir() and os.path.lexists(tree / path):
                aliases.append(entry.name)  # Record case collisions on the host filesystem.
            files += entry.isreg()
            if entry.issym():
                links[entry.name] = entry.linkname
            src.extract(entry, tree, filter='data')
        require(src.pax_headers.get('comment', pin['commit']) == pin['commit'], 'archive commit differs')
    for path, target in links.items():
        require(os.readlink(tree / path) == target, f'changed symlink {path}')
    license_file = tree / root / pin['license']
    require(license_file.is_file() and not license_file.is_symlink(), 'missing license')
    raw = license_file.read_bytes()
    blob = hashlib.sha1(b'blob %d\0' % len(raw) + raw).hexdigest()
    require(blob == pin['license_blob'], 'license differs from pinned Git blob')
    restored = restore_ignores(tree / root, pin) if pin['repo'] == 'zephyrproject-rtos/zephyr' else {}
    files += len(restored)
    # Model the same separate directory as the Rust and NetBeans comparisons.
    fixture = tree / 'link-fixture'
    fixture.mkdir()
    shutil.copyfile(license_file, fixture / 'LICENSE')
    os.link(fixture / 'LICENSE', fixture / 'LICENSE.hardlink')
    os.symlink('LICENSE', fixture / 'LICENSE.symlink')
    subprocess.run(['git', '-c', 'init.defaultBranch=main', 'init', '--template=', '-q', tree], check=True,
                   env={'PATH': os.environ['PATH'], 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull})
    return dict(archive_root=root, restored_ignores=restored, files=files, symlinks=len(links), case_collisions=aliases)


def inventory(tree):
    total = dict(files=0, symlinks=0, hardlinks=0, directories=0, gitignores=0, max_depth=0)
    digest = hashlib.sha256()
    hardlinks = {}
    for p in sorted(tree.rglob('*')):
        info = p.lstat()
        rel = p.relative_to(tree)
        total['max_depth'] = max(total['max_depth'], len(rel.parts))
        if stat.S_ISDIR(info.st_mode):
            kind, value = 'directories', ''
        elif stat.S_ISLNK(info.st_mode):
            kind, value = 'symlinks', os.readlink(p)
        elif stat.S_ISREG(info.st_mode):
            first = hardlinks.setdefault((info.st_dev, info.st_ino), rel) if info.st_nlink > 1 else rel
            kind, value = ('files', sha(p)) if first == rel else ('hardlinks', str(first))
            total['gitignores'] += p.name == '.gitignore'
        else:
            raise ValueError(p)
        total[kind] += 1
        digest.update(json.dumps([kind, str(rel), info.st_mode & 0o111, value]).encode() + b'\n')
    total['sha256'] = digest.hexdigest()
    return total


def check(tree, original):
    fixture = tree / 'link-fixture'
    require((fixture / 'LICENSE').samefile(fixture / 'LICENSE.hardlink'), 'hardlink missing')
    require((fixture / 'LICENSE').stat().st_nlink == 2, 'wrong link count')
    require(os.readlink(fixture / 'LICENSE.symlink') == 'LICENSE', 'symlink missing')
    require((tree / '.git').is_dir() and not tree.is_symlink(), 'missing repository')
    stats = inventory(tree)
    require(stats['gitignores'] > 0 and stats['symlinks'] == original['symlinks'] + 1, 'tree mismatch')
    require(stats['hardlinks'] == 1, 'unexpected hardlinks')
    require(stats['files'] >= original['files'] - len(original['case_collisions']) + 1, 'files missing')
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan', 'fetch', 'build', 'verify'], nargs='?', default='plan')
    action = parser.parse_args().action
    if action == 'plan':
        print(json.dumps(PINS, indent=2))
        return
    if sys.version_info < (3, 12):
        parser.error('use Python 3.12+ for tarfile data filtering')
    lock = sources(action == 'fetch')
    if action == 'fetch':
        return
    for name in PINS:
        pin = lock[name]
        root = BASE / name
        recipe = sha(Path(__file__))
        if action == 'build' and not root.exists():
            with tempfile.TemporaryDirectory(dir=BASE) as stage:
                held = Path(stage) / 'held'
                tree = held / 'tree'
                tree.mkdir(parents=True)
                original = extract(tree, ARCHIVES / f'{name}.tar.gz', pin)
                stats = check(tree, original)
                save(held / 'manifest.json', dict(id='blind-ffd-' + name, split='held', files={}, source=pin,
                     recipe_sha256=recipe, origin=original, tree=stats,
                     tree_files=stats['files'] + stats['symlinks'] + stats['hardlinks'],
                     notes=['Complete release archive, empty git init, link-fixture with two hardlinked copies '
                            'of the project license and one relative symlink. Only for --only ffd.']))
                root.mkdir()
                held.rename(root / 'held')
        else:
            manifest = json.loads((root / 'held/manifest.json').read_text())
            require(manifest['source'] == pin and manifest['recipe_sha256'] == recipe, 'source or recipe differs')
            stats = check(root / 'held/tree', manifest['origin'])
            require(manifest['tree'] == stats, f'{name}: tree changed')
        print(name, stats, flush=True)


if __name__ == '__main__':
    main()
