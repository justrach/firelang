#!/usr/bin/env python3
"""Exercise the dev build helper offline with a local Git fixture and shell stubs."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

import build_blood_dev as dev


class BloodDevTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.out = root / 'dev tools'
        self.repo = root / 'fixture'
        self.release = self.repo / '.github/release'
        self.release.mkdir(parents=True)
        self.git('init', '-q', '-b', 'dev')
        (self.release / 'lib.sh').write_text('version_of() { echo 1.2.3; }\n')
        self.script('seed.sh', """
case "$1" in
  linux-x86_64|macos-arm64) test "$BLOOD_CALLS/$BLOOD_STD_STORE" = off/0 ;;
  *) exit 1 ;;
esac
test -z "${GH_TOKEN-}${GITHUB_TOKEN-}${BLOOD_RELEASE_REPO-}"
test "$GITHUB_PATH" = /dev/null
mkdir "$BLOOD_SEED_DIR"
cd "$BLOOD_SEED_DIR"
printf archive > "blood-1.0.0-$1.tar.gz"
printf '#!/bin/sh\\necho blood 1.0.0\\n' > blood
chmod +x blood
""")
        self.script('build.sh', """
test "$5" = dev
case "$1" in
  linux) target=linux-x64 ;;
  macos) target=macos-arm64 ;;
  *) exit 1 ;;
esac
test "$(command -v blood)" = "$BLOOD_SEED_DIR/blood"
test -z "${GH_TOKEN-}${GITHUB_TOKEN-}${BLOOD_RELEASE_REPO-}"
test "$HOME" = "${BLOOD_SEED_DIR%/*}/workers/$2/home"
test "$TMPDIR" = "${HOME%/*}/tmp/"
test "$RUNNER_TEMP" = "$TMPDIR$2"
mkdir -p "$4" "$RUNNER_TEMP"
mkdir "$HOME/private" "${TMPDIR}private" "$RUNNER_TEMP/workspace"
cd "$RUNNER_TEMP/workspace"
printf '#!/bin/sh\\necho %s %s\\n' "$2" "$3" > "$2"
tar czf "$4/$2-$3-$target.tar.gz" "$2"
""")
        self.hash = hashlib.sha256(b'archive').hexdigest()
        pin = {'tag': 'v1.0.0', 'sha256': {'macos-arm64': self.hash, 'linux-x86_64': self.hash}}
        (self.release / 'seed.json').write_text(json.dumps(pin))
        self.sha = self.snapshot()

    def git(self, *args):
        env = dict(PATH='/usr/bin:/bin', HOME=str(self.repo.parent), GIT_CONFIG_NOSYSTEM='1')
        return subprocess.check_output(['git', *args], cwd=self.repo, env=env, text=True).strip()

    def snapshot(self):
        self.git('add', '.github')
        self.git('-c', 'user.name=fixture', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
        return self.git('rev-parse', 'HEAD')

    def script(self, name, body):
        path = self.release / name
        path.write_text('#!/bin/sh\nset -eu\n' + body)
        path.chmod(0o755)

    def build(self, ref='dev', host=('Darwin', 'arm64'), only=None, jobs=1, macos_source=False,
              shared_stage=False, cleanup=None):
        with patch.object(dev, 'REPO', str(self.repo)), patch.object(dev.platform, 'system', return_value=host[0]), \
                patch.object(dev.platform, 'machine', return_value=host[1]), \
                patch.dict(os.environ, GH_TOKEN='dummy', GITHUB_TOKEN='dummy', BLOOD_RELEASE_REPO='wrong'):
            before = os.environ['PATH']
            dev.build(self.out, ref, only, jobs=jobs, macos_source=macos_source, shared_stage=shared_stage,
                      cleanup=cleanup)
            self.assertEqual(os.environ['PATH'], before)

    def verify(self, only=None, host=('Darwin', 'arm64')):
        with patch.object(dev, 'REPO', str(self.repo)), patch.object(dev.platform, 'system', return_value=host[0]), \
                patch.object(dev.platform, 'machine', return_value=host[1]):
            dev.verify_dev(self.out, only)

    def test_dev_moved_without_version_change(self):
        self.build()
        before = {p: p.read_bytes() for p in self.out.iterdir()}
        self.verify()
        (self.release / 'lib.sh').write_text('version_of() { echo 1.2.3; }\n# new sources\n')
        new = self.snapshot()
        with self.assertRaisesRegex(dev.DevMoved, f'built {self.sha}, live {new}'):
            self.verify()
        self.assertEqual({p: p.read_bytes() for p in self.out.iterdir()}, before)

    def test_verify_every_binary_before_network(self):
        self.build()
        with patch.object(dev.subprocess, 'check_output') as remote:
            for tool in dev.TOOLS:
                binary = self.out / tool
                old = binary.read_bytes()
                binary.write_bytes(old + b'changed')
                with self.assertRaisesRegex(SystemExit, f'{tool}: .*SHA-256 mismatch'):
                    self.verify()
                binary.write_bytes(old)
            remote.assert_not_called()

    def test_verify_bad_receipt_or_remote(self):
        self.build(self.sha)
        self.verify()
        with self.assertRaisesRegex(SystemExit, 'expected a Blood source build'):
            self.verify(host=('Linux', 'x86_64'))
        with patch.object(dev.subprocess, 'check_output', return_value=self.sha + '\trefs/heads/main\n'):
            with self.assertRaisesRegex(SystemExit, 'unexpected response'):
                self.verify()
        self.git('branch', '-m', 'another')
        with self.assertRaisesRegex(SystemExit, 'could not resolve'):
            self.verify()
        (self.out / 'provenance.json').write_text('{')
        with self.assertRaisesRegex(SystemExit, 'unreadable Blood provenance'):
            self.verify()

    def test_linux_x64_bawk_only(self):
        self.build(self.sha, ('Linux', 'x86_64'), 'bawk')
        self.verify('bawk', ('Linux', 'x86_64'))
        with self.assertRaisesRegex(SystemExit, 'bfd: missing'):
            self.verify(host=('Linux', 'x86_64'))
        info = json.loads((self.out / 'provenance.json').read_text())
        self.assertEqual(info['platform'], 'linux-x64')
        self.assertEqual(info['seed']['platform'], 'linux-x86_64')
        self.assertEqual(set(info['tools']), {'bawk'})
        self.assertEqual(set(p.name for p in self.out.iterdir()), {'bawk', 'provenance.json'})
        self.assertEqual(info['tools']['bawk']['sha256'], hashlib.sha256((self.out / 'bawk').read_bytes()).hexdigest())

    def test_optional_bsed_only(self):
        self.build(self.sha, only='bsed')
        self.verify('bsed')
        with self.assertRaisesRegex(SystemExit, 'bfd: missing'):
            self.verify()
        info = json.loads((self.out / 'provenance.json').read_text())
        self.assertEqual(set(info['tools']), {'bsed'})

    def test_current_then_pinned(self):
        (self.release / 'lib.sh').write_text('version_of() { echo 1.2.4; }\n')
        current = self.snapshot()
        for ref, sha, version in [('dev', current, '1.2.4'), (self.sha, self.sha, '1.2.3')]:
            self.out = self.out.parent / ref
            self.build(ref)
            info = json.loads((self.out / 'provenance.json').read_text())
            self.assertEqual((info['ref'], info['commit']), (ref, sha))
            self.assertEqual(info['seed']['archive_sha256'], self.hash)
            self.assertEqual(set(info['tools']), {'bfd', 'bdu', 'bgrep', 'bjq', 'bawk'})
            for tool, meta in info['tools'].items():
                self.assertEqual(meta['version'], version)
                self.assertEqual(meta['sha256'], hashlib.sha256((self.out / tool).read_bytes()).hexdigest())

    def source_fixture(self):
        # A rejected archive must stay rejected. Direct builds use a fresh workspace.
        self.script('build.sh', 'exit 99\n')
        with (self.release / 'lib.sh').open('a') as f:
            f.write('app_of() { if [ "$1" = bawk ]; then echo bawk2; else echo "$1"; fi; }\n')
        for path in ('std', 'pkg', 'apps/bdev', 'tools', 'compiler'):
            (self.repo / path).mkdir(parents=True)
            (self.repo / path / 'stub').touch()
        for tool in dev.TOOLS:
            app = 'bawk2' if tool == 'bawk' else tool
            package = self.repo / 'apps' / app
            package.mkdir()
            (package / 'package.blood').write_text(f'{app}.main\n')
        (self.repo / 'tools/release-tarball-lib.sh').write_text("""
rt_args() {
    test "$1 $2 $3" = "--channel dev --app"
    test "$7" = "$BLOOD_SEED_DIR/blood"
    entry=$(cat "apps/$4/package.blood")
}
""")
        self.git('config', 'uploadpack.allowfilter', 'true')
        self.git('add', 'std', 'pkg', 'apps', 'tools', 'compiler')
        return self.snapshot()

    def test_macos_source(self):
        sha = self.source_fixture()
        with self.assertRaises(subprocess.CalledProcessError) as rejected:
            self.build(only='bfd')
        self.assertEqual(rejected.exception.returncode, 99)
        self.assertFalse(self.out.exists())

        run = subprocess.run
        stages = {tool: [] for tool in dev.TOOLS}

        def source_tool(cmd, **kwargs):
            if cmd[1] != '--db' and cmd[0] not in ('/usr/bin/strip', '/usr/bin/codesign'):
                return run(cmd, **kwargs)
            env = kwargs['env']
            base = Path(env['RUNNER_TEMP'])
            tool = base.name
            app = 'bawk2' if tool == 'bawk' else tool
            binary = Path(env['BLOOD_SEED_DIR']).parent / 'bin' / tool
            if cmd[1] == '--db':
                self.assertEqual(cmd[0], Path(env['BLOOD_SEED_DIR']) / 'blood')
                self.assertEqual(cmd[2], base / 'db')
                workspace = kwargs['cwd']
                self.assertEqual(workspace, base / 'workspace')
                self.assertEqual({p.name for p in (workspace / 'apps').iterdir()}, {app, 'bdev'})
                self.assertFalse((workspace / 'compiler').exists())
                self.assertEqual((workspace / 'workspace.blood').read_text(),
                                 f'Workspace {{ members: ["std", "pkg/**", "apps/{app}"] }}\n')
                if cmd[3] == 'load':
                    self.assertEqual(cmd[4:], ('--stage-only', '.'))
                else:
                    self.assertEqual(cmd[3:], ('build', '--target', 'arm64-apple-darwin', app + '.main', '-o', binary))
                    binary.write_text(f'#!/bin/sh\necho {tool} 1.2.3\n')
                    binary.chmod(0o755)
                stages[tool].append(cmd[3])
            else:
                self.assertEqual(cmd[-1], binary)
                stages[tool].append(cmd[:-1])
            return subprocess.CompletedProcess(cmd, 0)

        def fail_signature(cmd, **kwargs):
            if cmd[:2] == ('/usr/bin/codesign', '--verify'):
                raise subprocess.CalledProcessError(1, cmd)
            return source_tool(cmd, **kwargs)

        with patch.object(subprocess, 'run', fail_signature), self.assertRaises(subprocess.CalledProcessError):
            self.build(only='bfd', macos_source=True)
        self.assertFalse(self.out.exists())
        stages['bfd'].clear()
        with patch.object(subprocess, 'run', source_tool):
            self.build(jobs=3, macos_source=True)
        self.verify()
        info = json.loads((self.out / 'provenance.json').read_text())
        self.assertEqual((info['commit'], info['build_method']), (sha, 'macos-source'))
        self.assertEqual(info['seed']['archive_sha256'], self.hash)
        self.assertEqual(info['tools']['bawk']['entry'], 'bawk2.main')
        for tool in dev.TOOLS:
            self.assertEqual(stages[tool], ['load', 'build', ('/usr/bin/strip', '-x'),
                                            ('/usr/bin/codesign', '--force', '--sign', '-', '--timestamp=none'),
                                            ('/usr/bin/codesign', '--verify', '--strict', '--verbose=2')])
            self.assertNotIn('archive_sha256', info['tools'][tool])
            self.assertEqual(info['tools'][tool]['sha256'], dev.digest(self.out / tool))

    def test_shared_stage_keeps_builds_private(self):
        sha = self.source_fixture()
        run = subprocess.run
        apps = ['bfd', 'bdu', 'bgrep', 'bjq', 'bawk2']
        loaded, built = [], []

        def source_tool(cmd, **kwargs):
            if cmd[0] in ('/usr/bin/strip', '/usr/bin/codesign'):
                return subprocess.CompletedProcess(cmd, 0)
            if cmd[1] != '--db':
                return run(cmd, **kwargs)
            env = kwargs['env']
            self.assertEqual((env['BLOOD_CALLS'], env['BLOOD_STD_STORE']), ('off', '0'))
            base = Path(env['RUNNER_TEMP'])
            db, workspace = cmd[2], kwargs['cwd']
            self.assertEqual((db, workspace), (base / 'db', base / 'workspace'))
            self.assertEqual((workspace / 'workspace.blood').read_text(),
                             'Workspace { members: ["std", "pkg/**", "apps/bfd", "apps/bdu", '
                             '"apps/bgrep", "apps/bjq", "apps/bawk2"] }\n')
            self.assertEqual({p.name for p in (workspace / 'apps').iterdir()}, {*apps, 'bdev'})
            if cmd[3] == 'load':
                self.assertEqual(cmd[4:], ('--stage-only', '.'))
                self.assertFalse(built)
                checkout = Path(env['BLOOD_SEED_DIR']).parent / 'src'
                self.assertFalse((checkout / 'compiler').exists())
                self.assertTrue((checkout / 'tools/release-tarball-lib.sh').is_file())
                self.assertEqual((workspace / 'std/stub').read_bytes(), b'')
                self.assertFalse((workspace / 'std/stub').samefile(checkout / 'std/stub'))
                loaded.append(base)
                (db / 'state').write_bytes(b'staged')
            else:
                self.assertEqual(len(loaded), 1)
                tool = base.name
                binary = Path(env['BLOOD_SEED_DIR']).parent / 'bin' / tool
                app = 'bawk2' if tool == 'bawk' else tool
                self.assertEqual(cmd[3:], ('build', '--target', 'arm64-apple-darwin', app + '.main', '-o', binary))
                for member in ('workspace/std/stub', 'db/state'):
                    src, dst = loaded[0] / member, base / member
                    self.assertFalse(dst.samefile(src))
                    self.assertEqual(dst.read_bytes(), src.read_bytes())
                    dst.write_text(tool)
                    self.assertNotEqual(dst.read_bytes(), src.read_bytes())
                binary.write_text(f'#!/bin/sh\necho {tool} 1.2.3\n')
                binary.chmod(0o755)
                built.append(tool)
            return subprocess.CompletedProcess(cmd, 0)

        # Replaying a pinned receipt must materialize the old tree, even
        # after the default branch has advanced.
        for ref in ('dev', sha):
            with self.subTest(ref=ref):
                loaded.clear()
                built.clear()
                if ref != 'dev':
                    (self.repo / 'std/stub').write_text('newer')
                    self.git('add', 'std/stub')
                    self.snapshot()
                    self.out = self.out.parent / 'replay'
                with patch.object(subprocess, 'run', source_tool), ExitStack() as cleanup:
                    self.build(ref, jobs=2, macos_source=True, shared_stage=True,
                               cleanup=cleanup if ref == 'dev' else None)
                    self.assertEqual(loaded[0].exists(), ref == 'dev')
                self.assertFalse(loaded[0].exists())
                if ref == 'dev':
                    self.verify()
                else:
                    with self.assertRaises(dev.DevMoved):
                        self.verify()
                info = json.loads((self.out / 'provenance.json').read_text())
                self.assertEqual((info['commit'], info['shared_stage']), (sha, apps))
                self.assertEqual(list(info['tools']), list(dev.TOOLS))
                self.assertCountEqual(built, dev.TOOLS)

    def test_shared_stage_requires_multiple_source_builds(self):
        for args in ({}, {'macos_source': True, 'only': 'bfd'}):
            with self.assertRaisesRegex(SystemExit, 'requires all five tools'):
                self.build(shared_stage=True, **args)
        self.assertFalse(self.out.exists())

    def test_failed_stage_stops_before_build(self):
        self.source_fixture()
        run = subprocess.run
        commands = []

        def fail_load(cmd, **kwargs):
            if cmd[1] == '--db':
                commands.append(cmd[3])
                raise subprocess.CalledProcessError(1, cmd)
            return run(cmd, **kwargs)

        with patch.object(subprocess, 'run', fail_load), self.assertRaises(subprocess.CalledProcessError):
            self.build(jobs=2, macos_source=True, shared_stage=True)
        self.assertEqual(commands, ['load'])
        self.assertFalse(self.out.exists())

    def test_macos_source_rejects_invalid_inputs(self):
        with self.assertRaisesRegex(SystemExit, 'requires macOS'):
            self.build(host=('Linux', 'x86_64'), macos_source=True)
        with self.assertRaisesRegex(SystemExit, 'known Blood tool'):
            self.build(only='../bfd', macos_source=True)
        self.source_fixture()
        (self.repo / 'apps/bfd/package.blood').write_text('--target\n')
        self.git('add', 'apps')
        self.snapshot()
        with self.assertRaisesRegex(SystemExit, 'invalid entry point'):
            self.build(only='bfd', macos_source=True)
        with (self.release / 'lib.sh').open('a') as f:
            f.write('app_of() { echo ../bfd; }\n')
        self.snapshot()
        with self.assertRaisesRegex(SystemExit, 'invalid app directory'):
            self.build(only='bfd', macos_source=True)
        self.assertFalse(self.out.exists())

    def test_no_other_compiler_on_seed_loss(self):
        path = self.release / 'build.sh'
        path.write_text(path.read_text() + 'rm "$BLOOD_SEED_DIR/blood"\n')
        self.snapshot()
        with self.assertRaisesRegex(SystemExit, 'pinned seed compiler missing'):
            self.build()
        self.assertFalse(self.out.exists())

    def test_parallel_matches_serial(self):
        self.build()
        serial = json.loads((self.out / 'provenance.json').read_text())
        self.out = self.out.parent / 'parallel tools'
        run = subprocess.run
        pair = Barrier(2, timeout=10)

        def together(cmd, **kwargs):
            if cmd[0] == '.github/release/build.sh' and cmd[2] in ('bfd', 'bdu'):
                pair.wait()  # A serial build cannot advance to the second tool.
            return run(cmd, **kwargs)

        with patch.object(subprocess, 'run', together):
            self.build(jobs=2)
        self.verify()
        parallel = json.loads((self.out / 'provenance.json').read_text())
        self.assertEqual((serial['build_jobs'], parallel['build_jobs']), (1, 2))
        self.assertEqual(serial['commit'], parallel['commit'])
        self.assertEqual(serial['seed'], parallel['seed'])
        for tool in dev.TOOLS:
            self.assertEqual(serial['tools'][tool]['sha256'], parallel['tools'][tool]['sha256'])

    def test_parallel_seed_lost_or_replaced(self):
        run = subprocess.run
        for replacement in (None, b'#!/bin/sh\necho blood 1.0.0\n# replaced\n'):
            with self.subTest(replacement=replacement):
                # Wait for all five archives so no worker can mask the final seed check.
                finished = Barrier(len(dev.TOOLS), timeout=10)

                def change_seed(cmd, **kwargs):
                    result = run(cmd, **kwargs)
                    if cmd[0] == '.github/release/build.sh' and finished.wait() == 0:
                        compiler = Path(kwargs['env']['BLOOD_SEED_DIR']) / 'blood'
                        if replacement is None:
                            compiler.unlink()
                        else:
                            compiler.write_bytes(replacement)
                    return result

                with patch.object(subprocess, 'run', change_seed), \
                        self.assertRaisesRegex(SystemExit, 'pinned seed compiler changed during build'):
                    self.build(jobs=len(dev.TOOLS))
                self.assertFalse(self.out.exists())

    def test_job_limits(self):
        for jobs in (0, 6):
            with self.assertRaisesRegex(SystemExit, 'expected 1 to 5 build jobs'):
                self.build(jobs=jobs)
        self.build(only='bfd', jobs=5)
        info = json.loads((self.out / 'provenance.json').read_text())
        self.assertEqual(info['build_jobs'], 1)
        self.assertEqual(set(info['tools']), {'bfd'})

    def test_bad_seed_no_output(self):
        (self.release / 'seed.json').write_text(json.dumps({'tag': 'v1.0.0', 'sha256': {'macos-arm64': '0' * 64}}))
        self.snapshot()
        with self.assertRaisesRegex(SystemExit, 'SHA-256 mismatch'):
            self.build()
        self.assertFalse(self.out.exists())

    def test_late_failure_no_partial_output(self):
        path = self.release / 'build.sh'
        corrupt = 'if [ "$2" = bawk ]; then echo "echo wrong" >> "$2"; fi\n'
        path.write_text(path.read_text().replace('tar czf', corrupt + 'tar czf'))
        self.snapshot()
        for jobs in (1, 2):
            with self.subTest(jobs=jobs), self.assertRaisesRegex(SystemExit, 'binary version'):
                self.build(jobs=jobs)
            self.assertFalse(self.out.exists())

    def test_invalid_ref_or_existing_directory(self):
        with self.assertRaisesRegex(SystemExit, 'full lowercase'):
            self.build(self.sha[:12])
        self.out.mkdir()
        with self.assertRaisesRegex(SystemExit, 'existing output'):
            self.build()


if __name__ == '__main__':
    unittest.main()
