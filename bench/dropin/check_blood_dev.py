#!/usr/bin/env python3
"""Exercise the dev build helper offline with a local Git fixture and shell stubs."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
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
  linux-x86_64) test "$BLOOD_CALLS/$BLOOD_STD_STORE" = off/0 ;;
  macos-arm64) ;;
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
test "$RUNNER_TEMP" = "$TMPDIR$2"
mkdir -p "$4" "$RUNNER_TEMP"
cd "$RUNNER_TEMP"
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

    def build(self, ref='dev', host=('Darwin', 'arm64'), only=None):
        with patch.object(dev, 'REPO', str(self.repo)), patch.object(dev.platform, 'system', return_value=host[0]), \
                patch.object(dev.platform, 'machine', return_value=host[1]), \
                patch.dict(os.environ, GH_TOKEN='dummy', GITHUB_TOKEN='dummy', BLOOD_RELEASE_REPO='wrong'):
            before = os.environ['PATH']
            dev.build(self.out, ref, only)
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

    def test_no_other_compiler_on_seed_loss(self):
        path = self.release / 'build.sh'
        path.write_text(path.read_text() + 'rm "$BLOOD_SEED_DIR/blood"\n')
        self.snapshot()
        with self.assertRaisesRegex(SystemExit, 'pinned seed compiler missing'):
            self.build()
        self.assertFalse(self.out.exists())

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
        with self.assertRaisesRegex(SystemExit, 'binary version'):
            self.build()
        self.assertFalse(self.out.exists())

    def test_invalid_ref_or_existing_directory(self):
        with self.assertRaisesRegex(SystemExit, 'full lowercase'):
            self.build(self.sha[:12])
        self.out.mkdir()
        with self.assertRaisesRegex(SystemExit, 'existing output'):
            self.build()


if __name__ == '__main__':
    unittest.main()
