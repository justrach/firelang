"""Exercise local activation and invalidation without changing the checkout."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from build_edits import ROOT, driver
from resident_profile import LIVE_FEATURES, PROFILE, THRESHOLDS, install, load, overlay, signature


class Profile(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix='fire-profile-')
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name) / 'private checkout'
        self.fire = driver(ROOT, self.root)
        shutil.copy2(ROOT / 'bench/resident_profile.py', self.root / 'bench')
        shutil.copytree(ROOT / 'bench/resident_variants', self.root / 'bench/resident_variants')
        self.path = self.root / PROFILE
        self.setting = 'emit-scan-names-span-solver-proofs-link-keys-slice-share-terms-reparse-quick-fastlink-batch-bind-overlap-owner-sites-ahead-queue-witness-edges-tokens-front-arena-j8-m16'

    def test_names_and_thresholds(self):
        dest = self.path.parent
        for name in ['emit-j0', 'scan-j17', 'j8-emit', 'm0', 'j08', '../scan', 'scan;echo', 'emit\n',
                     'names-names', 'span-names', 'span-j0']:
            with self.assertRaises(ValueError):
                overlay(name, dest, self.root)
        for threshold in THRESHOLDS:
            overlay(f'm{threshold}', dest, self.root)
            data = (dest / 'tune_m.fire').read_text()
            self.assertEqual(data.count('def '), 1)
            self.assertIn(f'ce(165)<{threshold}||', data)

    def test_token_overlay(self):
        dest = self.path.parent
        overlay('tokens', dest, self.root)
        for f in ['00front.fire', 'tune_tokens.fire', 'tune_arena.fire']:
            self.assertTrue((dest / f).is_file())
        original = signature(self.root)
        (self.root / 'bench/resident_variants/tokens.fire').unlink()
        self.assertNotEqual(original, signature(self.root))

    def test_receipt_and_cas(self):
        sig = signature(self.root)
        self.assertEqual(sig, signature(ROOT))
        # Isolated mode in the actual driver ignores PYTHON_CPU_COUNT.
        script = 'from resident_profile import signature; print(signature())'
        for count in ('1', '9'):
            value = subprocess.check_output([sys.executable, '-B', '-c', script], cwd=self.root / 'bench',
                                            text=True, env={**os.environ, 'PYTHON_CPU_COUNT': count})
            self.assertEqual(sig, value.strip())
        self.assertEqual(load(self.root), 'default')
        install(self.setting, 'default', sig, self.root)
        original = self.path.read_bytes()
        self.assertEqual(load(self.root), self.setting)
        with self.assertRaises(RuntimeError):
            install('j1', 'default', sig, self.root)
        with self.assertRaises(RuntimeError):
            install('j1', self.setting, 'stale', self.root)
        self.assertEqual(self.path.read_bytes(), original)
        self.path.chmod(0o644)
        self.assertEqual(load(self.root), 'default')
        self.path.chmod(0o600)
        self.path.write_bytes(original.replace(b'j8', b'j7'))
        self.assertEqual(load(self.root), 'default')
        self.path.write_bytes(original)
        other = self.path.with_suffix('.other')
        self.path.rename(other)
        self.path.symlink_to(other)
        self.assertEqual(load(self.root), 'default')
        self.path.unlink()
        other.rename(self.path)
        install('default', self.setting, sig, self.root)
        self.assertFalse(self.path.exists())

    def test_activation(self):
        # Observe the settings at the boundary between firec and its
        # resident driver. This edit belongs only to the private checkout.
        switches = tuple('FIRE_LIVE_' + key.upper() for key in LIVE_FEATURES)
        keys = ('FIRE_JOBS', *switches)
        script = self.root / 'bootstrap/live/driver.py'
        source = script.read_text().replace('    inputs = (source, STD)',
            f'    keys = {keys!r}\n'
            '    (BUILD / "jobs").write_text(" ".join(os.environ.get(k, "auto") for k in keys))\n'
            '    inputs = (source, STD)')
        script.write_text(source)
        jobs = self.path.parent / 'jobs'
        receipt = self.path.parent / 'firelive.sha256'
        program = self.root / 'input.fire'
        output = self.root / 'output'
        good = 'def step(x: u64) : u64 requires x < 10 ensures result < 11 := x + 1\n#eval step(3)\n'
        env = {k: v for k, v in os.environ.items() if not k.startswith('FIRE_')}
        env['FIRE_CACHE_VERIFY'] = '1'

        def build(text=good, expected=b'built\n', **options):
            program.write_text(text)
            proc = subprocess.run([self.fire, 'build', '--resident', program, '-o', output], input=b'build\n',
                                  env={**env, **options}, capture_output=True, timeout=120)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout, expected, proc.stderr)
            return proc.stderr

        sig = signature(self.root)
        install(self.setting, 'default', sig, self.root)
        build()
        self.assertIn('setting ' + self.setting, receipt.read_text())
        self.assertEqual(jobs.read_text(), ' '.join(['8', *['1'] * len(switches)]))
        binary = output.read_bytes()
        message = build(good.replace('x + 1', 'x + 2'), b'failed\n', FIRE_JOBS='1',
                        **dict.fromkeys(switches, '0'))
        self.assertIn(b'cannot prove postcondition', message)
        self.assertEqual(output.read_bytes(), binary)
        self.assertEqual(jobs.read_text(), ' '.join(['1', *['0'] * len(switches)]))
        # A changed variant invalidates selection before shaking. Even
        # syntactically invalid trial code cannot affect the standard build.
        (self.root / 'bench/resident_variants/emit.fire').write_text('def smN(n):=(')
        self.assertEqual(load(self.root), 'default')
        build()
        self.assertNotIn('setting ', receipt.read_text())
        self.assertEqual(jobs.read_text(), ' '.join(['auto'] * len(keys)))
        self.assertEqual(output.read_bytes(), binary)


if __name__ == '__main__':
    unittest.main()
