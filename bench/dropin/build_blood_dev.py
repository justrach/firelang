#!/usr/bin/env python3
"""Build Blood's macOS arm64 or Linux x64 CLIs from a single checkout.

This executes upstream code. Use a disposable host without credentials. Requires
jq and the upstream release toolchain. Only child processes use the temporary seed.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

REPO = 'https://github.com/anomalyco/blood.git'
# The compiler seed uses a different platform spelling from Linux tool archives.
TARGETS = {('Darwin', 'arm64'): ('macos-arm64', 'macos-arm64'),
           ('Linux', 'x86_64'): ('linux-x64', 'linux-x86_64')}
TOOLS = ('bfd', 'bdu', 'bgrep', 'bjq', 'bawk')
# Built only on request, so default builds and their receipts stay the same.
OPTIONAL_TOOLS = ('bsed',)
STALE_BEFORE_LAUNCH = 76


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def targets():
    host = platform.system(), platform.machine()
    if host not in TARGETS:
        raise SystemExit('requires macOS on arm64 or Linux on x86_64')
    return TARGETS[host]


class DevMoved(SystemExit):
    """The local build is intact, but dev has advanced since it was built."""


def verify_dev(out, only=None, *, announce=True):
    """Check a local build against its receipt and query dev last, without running any binary."""
    target, _ = targets()
    try:
        info = json.loads((out / 'provenance.json').read_text())
    except (OSError, ValueError) as e:
        raise SystemExit(f'unreadable Blood provenance: {e}') from e
    if (not isinstance(info, dict) or info.get('repository') != REPO or info.get('platform') != target
            or not isinstance(info.get('tools'), dict)):
        raise SystemExit(f'expected a Blood source build for {target}')
    commit = info.get('commit')
    if not isinstance(commit, str) or not re.fullmatch('[0-9a-f]{40}', commit):
        raise SystemExit('invalid Blood commit in provenance.json')
    names = (only,) if only else TOOLS
    for tool in names:
        path = out / tool
        record = info['tools'].get(tool)
        if (not isinstance(record, dict) or path.is_symlink() or not path.is_file()
                or not os.access(path, os.X_OK) or digest(path) != record.get('sha256')):
            raise SystemExit(f'{tool}: missing executable or SHA-256 mismatch against provenance.json')
    ref = 'refs/heads/dev'
    with TemporaryDirectory() as home:
        env = dict(PATH='/usr/bin:/bin', HOME=home, GIT_CONFIG_NOSYSTEM='1',
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0')
        try:
            output = subprocess.check_output(['git', 'ls-remote', '--exit-code', REPO, ref],
                                             cwd=home, env=env, text=True, stdin=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.SubprocessError) as e:
            raise SystemExit(f'could not resolve Blood dev: {e}') from e
    match = re.fullmatch(r'([0-9a-f]{40})\trefs/heads/dev\n?', output)
    if not match:
        raise SystemExit('unexpected response for Blood dev')
    if commit != match[1]:
        raise DevMoved(f'Blood dev moved: built {commit}, live {match[1]}')
    if announce:
        print(f'{datetime.now(timezone.utc).isoformat()} Blood dev {commit} verified: {", ".join(names)}')
    return commit


def build(out, ref='dev', only=None, jobs=1, *, macos_source=False, shared_stage=False, cleanup=None):
    if shared_stage and (not macos_source or only is not None):
        raise SystemExit('--shared-stage requires all five tools with --macos-source')
    if only is not None and only not in TOOLS + OPTIONAL_TOOLS:
        raise SystemExit('expected a known Blood tool')
    if not 1 <= jobs <= len(TOOLS):
        raise SystemExit(f'expected 1 to {len(TOOLS)} build jobs')
    if ref != 'dev' and not re.fullmatch('[0-9a-f]{40}', ref):
        raise SystemExit('expected dev or a full lowercase Git commit SHA')
    if os.path.lexists(out):
        raise SystemExit(f'refusing to replace existing output: {out}')
    target, seed_target = targets()
    if macos_source and target != 'macos-arm64':
        raise SystemExit('--macos-source requires macOS on arm64')
    os_name = target.split('-')[0]

    out.parent.mkdir(parents=True, exist_ok=True)
    # A hosted measurement can own the temporary checkout until its
    # postflight ends. Ordinary builds still remove it before returning.
    with ExitStack() as local_cleanup:
        owner = cleanup if cleanup is not None else local_cleanup
        root = Path(owner.enter_context(TemporaryDirectory(dir=out.parent))).resolve()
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
        # Match both upstream release-tool.yml build jobs.
        env.update(BLOOD_CALLS='off', BLOOD_STD_STORE='0')

        def run(*args, capture=False, environ=None, cwd=src):
            result = subprocess.run(args, cwd=cwd, env=env if environ is None else environ, check=True, text=True,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if capture else None)
            if capture:
                return result.stdout.strip()

        run('git', 'init', '-q')
        revision = 'refs/heads/dev' if ref == 'dev' else ref
        if shared_stage:
            # Direct builds use the pinned compiler. Fetch the Git trees first
            # and batch the content for the release scripts and workspace in
            # one checkout. Keep apps/ complete for upstream's app mapping.
            run('git', 'remote', 'add', 'origin', REPO)
            run('git', 'config', 'remote.origin.promisor', 'true')
            run('git', 'config', 'remote.origin.partialclonefilter', 'blob:none')
            run('git', 'sparse-checkout', 'set', '--cone', '.github/release', 'tools', 'std', 'pkg', 'apps')
            run('git', 'fetch', '-q', '--depth=1', '--no-tags', '--filter=blob:none', 'origin', revision)
        else:
            run('git', 'fetch', '-q', '--depth=1', '--no-tags', REPO, revision)
        run('git', 'checkout', '-q', '--detach', 'FETCH_HEAD')
        commit = run('git', 'rev-parse', 'HEAD', capture=True)
        if ref != 'dev' and commit != ref:
            raise SystemExit(f'expected {ref}, checked out {commit}')
        metadata = dict(repository=REPO, ref=ref, commit=commit, platform=target,
                        resolved_at=datetime.now(timezone.utc).isoformat(), tools={})
        if macos_source:
            metadata['build_method'] = 'macos-source'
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
        names = (only,) if only else TOOLS
        workers = min(jobs, len(names))

        def worker_env(tool):
            base = root / 'workers' / tool
            home, tmp = base / 'home', base / 'tmp'
            home.mkdir(parents=True)
            tmp.mkdir()
            return dict(env, HOME=str(home), TMPDIR=str(tmp) + '/', RUNNER_TEMP=str(tmp / tool))

        def app_of(tool, local):
            app = run('bash', '-c', '. .github/release/lib.sh; app_of "$1"', 'bash', tool,
                      capture=True, environ=local)
            if not re.fullmatch(r'[a-z0-9]([a-z0-9-]*[a-z0-9])?', app):
                raise SystemExit(f'{tool}: invalid app directory')
            return app

        def clone_tree(source, dest, local):
            if sys.platform == 'darwin':
                # Request private copy-on-write clones on APFS. No hard links.
                dest.parent.mkdir(exist_ok=True, parents=True)
                run('/bin/cp', '-cR', source, dest, environ=local)
            else:
                shutil.copytree(source, dest, symlinks=True)

        def stage_sources(apps, local):
            base = Path(local['RUNNER_TEMP'])
            workspace, db = base / 'workspace', base / 'db'
            db.mkdir(parents=True)
            members = ['std', 'pkg/**', *(f'apps/{app}' for app in apps)]
            for path in ('std', 'pkg', *members[2:], 'apps/bdev'):
                clone_tree(src / path, workspace / path, local)
            (workspace / 'workspace.blood').write_text(
                f'Workspace {{ members: {json.dumps(members)} }}\n')
            run(compiler, '--db', db, 'load', '--stage-only', '.', cwd=workspace, environ=local)

        # Stage a single snapshot before the pool starts. A build can write to
        # both its database and working tree. Never share those writes or reuse
        # a snapshot across checkouts, even if tool versions haven't changed.
        if shared_stage:
            loader = worker_env('stage')
            apps = {tool: app_of(tool, loader) for tool in names}
            stage_sources(apps.values(), loader)
            metadata['shared_stage'] = list(apps.values())

        def compile_macos(tool, version, binary, local):
            # Use upstream's app mapping and manifest parser (bawk builds bawk2.main).
            app = apps[tool] if shared_stage else app_of(tool, local)
            entry = run('sh', '-eu', '-c', 'rt_prog=macos-source; . "$0"; rt_args "$@"; printf "%s" "$entry"',
                        'tools/release-tarball-lib.sh', '--channel', 'dev', '--app', app, tool, version,
                        compiler, binary.parent, capture=True, environ=local)
            if not re.fullmatch(r'[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)+', entry):
                raise SystemExit(f'{tool}: invalid entry point')

            base = Path(local['RUNNER_TEMP'])
            workspace, db = base / 'workspace', base / 'db'
            if shared_stage:
                snapshot = Path(loader['RUNNER_TEMP'])
                clone_tree(snapshot, base, local)
            else:
                stage_sources([app], local)
            run(compiler, '--db', db, 'build', '--target', 'arm64-apple-darwin', entry, '-o', binary,
                cwd=workspace, environ=local)
            if binary.is_symlink() or not binary.is_file():
                raise SystemExit(f'{tool}: expected a regular executable')
            if run(binary, '--version', capture=True, environ=local) != f'{tool} {version}':
                raise SystemExit(f'{tool}: unexpected binary version before stripping')
            run('/usr/bin/strip', '-x', binary, environ=local)
            run('/usr/bin/codesign', '--force', '--sign', '-', '--timestamp=none', binary, environ=local)
            run('/usr/bin/codesign', '--verify', '--strict', '--verbose=2', binary, environ=local)
            return dict(app=app, entry=entry)

        def build_tool(tool):
            # Upstream builds in RUNNER_TEMP/workspace. Give each tool a
            # private workspace, home and temporary directory, even when
            # multiple release scripts use the same checkout and seed.
            local = worker_env(tool)
            if shutil.which('blood', path=local['PATH']) != str(compiler):
                raise SystemExit('pinned seed compiler missing from build environment')
            version = run('bash', '-c', '. .github/release/lib.sh; version_of "$1"', 'bash', tool,
                          capture=True, environ=local)
            binary = stage / tool
            if macos_source:
                details = compile_macos(tool, version, binary, local)
            else:
                dist = root / 'dist' / tool
                run('.github/release/build.sh', os_name, tool, version, dist, 'dev', environ=local)
                archive = dist / f'{tool}-{version}-{target}.tar.gz'
                with tarfile.open(archive) as tar:
                    if not tar.getmember(tool).isfile():
                        raise SystemExit(f'{tool}: expected a regular file in {archive}')
                    binary.write_bytes(tar.extractfile(tool).read())
                binary.chmod(0o755)
                details = dict(archive_sha256=digest(archive))
            if run(binary, '--version', capture=True, environ=local) != f'{tool} {version}':
                raise SystemExit(f'{tool}: unexpected binary version')
            return tool, dict(version=version, sha256=digest(binary), **details)

        if workers == 1:
            metadata['tools'] = dict(map(build_tool, names))
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                metadata['tools'] = dict(pool.map(build_tool, names))
        metadata['build_jobs'] = workers
        if not compiler.is_file() or digest(compiler) != metadata['seed']['sha256']:
            raise SystemExit('pinned seed compiler changed during build')
        run('git', 'diff', '--exit-code', 'HEAD')
        (stage / 'provenance.json').write_text(json.dumps(metadata, indent=2) + '\n')
        stage.rename(out)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='directory for binaries and provenance.json')
    parser.add_argument('--only', choices=TOOLS + OPTIONAL_TOOLS,
                        help='build or check only the named CLI (bsed is built only this way)')
    parser.add_argument('--macos-source', action='store_true',
                        help='build local Apple Silicon executables without packaging release archives')
    parser.add_argument('--shared-stage', action='store_true',
                        help='stage all five macOS apps once, then build from private copies')
    parser.add_argument('--jobs', choices=range(1, len(TOOLS) + 1), type=int,
                        help='concurrent upstream builds (default 1). Does not change benchmark workers.')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--ref', default='dev', help='dev (default) or a full Git commit SHA')
    mode.add_argument('--verify-dev', action='store_true', help='verify an existing build against the live dev tip')
    args = parser.parse_args()
    if args.verify_dev:
        if args.jobs is not None:
            parser.error('--jobs applies only to builds')
        if args.macos_source or args.shared_stage:
            parser.error('--macos-source and --shared-stage apply only to builds')
        verify_dev(args.directory, args.only)
    else:
        build(args.directory, args.ref, args.only, jobs=args.jobs or 1,
              macos_source=args.macos_source, shared_stage=args.shared_stage)
