#!/usr/bin/env python3
"""Build Blood's macOS arm64 or Linux x64 CLIs using upstream release scripts.

This executes upstream code. Use a disposable host without credentials. Requires
jq and the upstream release toolchain. Only child processes use the temporary seed.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory

REPO = 'https://github.com/anomalyco/blood.git'
# The compiler seed uses a different platform spelling from Linux tool archives.
TARGETS = {('Darwin', 'arm64'): ('macos-arm64', 'macos-arm64'),
           ('Linux', 'x86_64'): ('linux-x64', 'linux-x86_64')}
TOOLS = ('bfd', 'bdu', 'bgrep', 'bjq', 'bawk')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def build(out, ref='dev', only=None):
    if ref != 'dev' and not re.fullmatch('[0-9a-f]{40}', ref):
        raise SystemExit('expected dev or a full lowercase Git commit SHA')
    if os.path.lexists(out):
        raise SystemExit(f'refusing to replace existing output: {out}')
    host = platform.system(), platform.machine()
    if host not in TARGETS:
        raise SystemExit('requires macOS on arm64 or Linux on x86_64')
    target, seed_target = TARGETS[host]
    os_name = target.split('-')[0]

    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        root = Path(tmp).resolve()
        if os.pathsep in str(root):
            raise SystemExit('output parent cannot contain a PATH separator')
        src, seed, stage = root / 'src', root / 'seed', root / 'bin'
        for directory in (src, stage, root / 'home', root / 'tmp'):
            directory.mkdir()
        # No inherited Git configuration, Actions files, tokens or signing environment.
        env = dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin',
                   HOME=str(root / 'home'), TMPDIR=str(root / 'tmp') + '/',
                   GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0',
                   BLOOD_SEED_DIR=str(seed), GITHUB_PATH=os.devnull)
        if os_name == 'linux':
            env.update(BLOOD_CALLS='off', BLOOD_STD_STORE='0')

        def run(*args, capture=False):
            result = subprocess.run(args, cwd=src, env=env, check=True, text=True,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if capture else None)
            if capture:
                return result.stdout.strip()

        run('git', 'init', '-q')
        run('git', 'fetch', '-q', '--depth=1', '--no-tags', REPO, 'refs/heads/dev' if ref == 'dev' else ref)
        run('git', 'checkout', '-q', '--detach', 'FETCH_HEAD')
        commit = run('git', 'rev-parse', 'HEAD', capture=True)
        if ref != 'dev' and commit != ref:
            raise SystemExit(f'expected {ref}, checked out {commit}')
        metadata = dict(repository=REPO, ref=ref, commit=commit, platform=target,
                        resolved_at=datetime.now(timezone.utc).isoformat(), tools={})
        print(f'Blood {ref} resolved to {commit}', flush=True)

        # Upstream verifies the pinned archive before unpacking it. Record both hashes.
        pin = json.loads((src / '.github/release/seed.json').read_text())
        run('.github/release/seed.sh', seed_target)
        archive_hash = digest(seed / f"blood-{pin['tag'][1:]}-{seed_target}.tar.gz")
        if archive_hash != pin['sha256'][seed_target]:
            raise SystemExit('seed archive SHA-256 mismatch')
        compiler = seed / 'blood'
        metadata['seed'] = dict(tag=pin['tag'], platform=seed_target, archive_sha256=archive_hash, sha256=digest(compiler),
                                version=run(compiler, '--version', capture=True))
        env['PATH'] = f"{seed}:{env['PATH']}"
        for tool in (only,) if only else TOOLS:
            if shutil.which('blood', path=env['PATH']) != str(compiler):
                raise SystemExit('pinned seed compiler missing from build environment')
            env['RUNNER_TEMP'] = str(root / 'tmp' / tool)
            version = run('bash', '-c', '. .github/release/lib.sh; version_of "$1"', 'bash', tool, capture=True)
            dist = root / 'dist' / tool
            run('.github/release/build.sh', os_name, tool, version, dist, 'dev')
            archive = dist / f'{tool}-{version}-{target}.tar.gz'
            binary = stage / tool
            with tarfile.open(archive) as tar:
                if not tar.getmember(tool).isfile():
                    raise SystemExit(f'{tool}: expected a regular file in {archive}')
                binary.write_bytes(tar.extractfile(tool).read())
            binary.chmod(0o755)
            if run(binary, '--version', capture=True) != f'{tool} {version}':
                raise SystemExit(f'{tool}: unexpected binary version')
            metadata['tools'][tool] = dict(version=version, sha256=digest(binary), archive_sha256=digest(archive))

        run('git', 'diff', '--exit-code', 'HEAD')
        (stage / 'provenance.json').write_text(json.dumps(metadata, indent=2) + '\n')
        stage.rename(out)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='new directory for binaries and provenance.json')
    parser.add_argument('--only', choices=TOOLS, help='build only the named CLI')
    parser.add_argument('--ref', default='dev', help='dev (default) or a full Git commit SHA')
    args = parser.parse_args()
    build(args.directory, args.ref, args.only)
