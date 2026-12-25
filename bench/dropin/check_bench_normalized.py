"""Exercise the comparison gate without reading any held-out queries."""
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import bench_normalized as bench
import fetch_blood


class BloodReleaseTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        self.platform = 'macos-arm64'
        self.binary = b'test binary'
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode='w:gz') as archive:
            for tool in ('bfd', 'bdu'):
                member = tarfile.TarInfo(tool)
                member.size = len(self.binary)
                archive.addfile(member, io.BytesIO(self.binary))
        self.data = buf.getvalue()
        digest = hashlib.sha256(self.data).hexdigest()
        self.pins = {(tool, '1.0'): {self.platform: digest} for tool in ('bfd', 'bdu')}
        self.base = 'https://anoma.ly/release'
        self.urls = {t: f'{self.base}/{t}/files/{digest}/{t}-1.0-{self.platform}.tar.gz' for t, _ in self.pins}

    def fetch(self, *, stable=True, verify=False):
        def download(req, timeout):
            tool = req.full_url.split('/')[4]
            expected = f'{self.base}/{tool}/cli/stable/{self.platform}' if stable else self.urls[tool]
            self.assertEqual(req.full_url, expected)
            response = io.BytesIO(self.data)
            response.geturl = lambda: self.urls[tool]
            return response

        with patch.object(fetch_blood, 'RELEASES', self.pins), patch.object(fetch_blood, 'urlopen', download), \
                patch('sys.stdout', new_callable=io.StringIO):
            fetch_blood.fetch(self.platform, self.out, require_stable=stable, verify=verify)

    def test_stable_and_pinned(self):
        self.fetch(stable=False)
        self.assertEqual((self.out / 'bfd').read_bytes(), self.binary)
        self.fetch(verify=True)
        (self.out / 'bdu').write_bytes(b'older')
        with self.assertRaisesRegex(SystemExit, 'bdu.*different'):
            self.fetch(verify=True)
        self.assertEqual((self.out / 'bdu').read_bytes(), b'older')

    def test_changed_release_does_not_mix_versions(self):
        (self.out / 'bfd').write_bytes(b'original')
        self.urls['bdu'] = self.urls['bdu'].replace('1.0-', '2.0-')
        with self.assertRaisesRegex(SystemExit, 'bdu stable release changed'):
            self.fetch()
        self.assertEqual((self.out / 'bfd').read_bytes(), b'original')
        self.assertFalse((self.out / 'bdu').exists())

    def test_wrong_digest(self):
        self.data += b'corrupt'
        for stable in (True, False):
            with self.assertRaisesRegex(SystemExit, 'SHA-256 mismatch'):
                self.fetch(stable=stable)
        self.assertEqual(list(self.out.iterdir()), [])


def cases(jobs=1, split=None, *, flat_jq=False):
    refs = {t: t for t in ('awk', 'jq', 'rg', 'fd', 'du')}
    rows = bench.build_workloads(refs, Path('fire'), Path('blood'), jobs, ['file'], split, flat_jq=flat_jq)
    return {r['name']: r for r in rows}


class ComparisonTest(unittest.TestCase):
    def test_shared_locale(self):
        self.assertEqual(bench.make_env(Path('home'))['LC_ALL'], 'C')
        env = bench.make_env(Path('home'), 'en_US.UTF-8')
        self.assertEqual((env['LANG'], env['LC_ALL']), ('en_US.UTF-8', 'en_US.UTF-8'))

    def test_flat_package_pairs(self):
        self.assertFalse(any(k.startswith('jq-flat-') for k in cases(split='dev')))
        stub = SimpleNamespace(condition='.size >= 7', projection='.section')
        with patch.dict(sys.modules, {'flat_jq_held': stub, 'held_out': None}):
            dev = cases(split='dev', flat_jq=True)
            held = cases(split='held', flat_jq=True)
        self.assertNotEqual(dev['jq-flat-select-ndjson']['ref_cmd'], held['jq-flat-select-ndjson']['ref_cmd'])
        for rows in (dev, held):
            self.assertEqual(len(rows), 4)
            select = rows['jq-flat-select-ndjson']['ref_cmd'][2]
            self.assertTrue(rows['jq-flat-project-ndjson']['ref_cmd'][2].startswith(select + ' | .'))
            for query in ('select', 'project'):
                expr = rows[f'jq-flat-{query}-ndjson']['ref_cmd'][2]
                for form, prefix, path in [('ndjson', '', 'packages.ndjson'), ('array', '.[] | ', 'packages.json')]:
                    w = rows[f'jq-flat-{query}-{form}']
                    self.assertEqual((w['tool'], w['norm'], w['time_ref']), ('jq', 'bytes', True))
                    for role in ('ref', 'cand', 'blood'):
                        self.assertEqual(w[role + '_cmd'][1:], ['-c', prefix + expr, path])

    def test_flat_package_options(self):
        base = ['bench', '--flat-jq', '--candidate-dir', 'fire', '--blood-dir', 'blood']
        public = ['--corpus-root', 'data', '--split', 'dev']
        with patch.object(bench, 'run_benchmark') as run:
            for extra in ([], public + ['--threads', '4'], public + ['--only', 'awk'], public + ['--parallel-only']):
                with patch.object(sys, 'argv', base + extra), patch.object(sys, 'stderr', io.StringIO()), self.assertRaises(SystemExit):
                    bench.main()
            run.assert_not_called()
            with patch.object(sys, 'argv', base + public):
                bench.main()
            self.assertEqual(run.call_args.args[0].only, ['jq'])

    def test_parallel_only(self):
        rows = cases(4, 'dev')
        chosen = [w for w in rows.values() if bench.parallel_workload(w)]
        self.assertEqual({w['tool'] for w in chosen}, {'grep', 'du', 'fd'})
        self.assertEqual({w['name'] for w in chosen if w['tool'] == 'grep'},
                         {'grep-tree-list', 'grep-tree-lines'})
        for w in chosen:
            for tag in ('cand_cmd', 'blood_cmd'):
                cmd = w[tag]
                self.assertEqual(cmd[cmd.index('-j') + 1], '4')

    def test_workers(self):
        for jobs in (1, 4):
            for split in (None, 'dev'):
                for w in cases(jobs, split).values():
                    sort = jobs > 1 and w['tool'] == 'fd'
                    self.assertEqual(w['norm'], 'sorted-lines' if sort else 'bytes', w['name'])
                    if w['tool'] in ('grep', 'fd', 'du'):
                        expected = '1' if w['name'].endswith('-1t') else str(jobs)
                        for cmd in (w['cand_cmd'], w['blood_cmd']):
                            self.assertEqual(cmd[cmd.index('-j') + 1], expected, w['name'])
                        if w['tool'] != 'du':
                            cmd = w['ref_cmd']
                            self.assertEqual(cmd[cmd.index('-j') + 1], expected, w['name'])

    def compare(self, outputs, jobs=1, rounds=1):
        workload = cases(jobs)['fd-ext-fire']

        def command(argv, cwd, env):
            code, data = next(replies)
            return subprocess.CompletedProcess(argv, code, data, b''), 1.0

        replies = iter(outputs)
        with patch.object(bench, 'time_cmd', command):
            samples, status, failed, _ = bench.measure(workload, None, {}, 0, rounds)
        return samples, failed

    def test_single_thread_order_and_exit(self):
        good = (0, b'a\nb\n')
        for bad in [(0, b'b\na\n'), (2, good[1]), (0, b'a\nb')]:
            for pos, role in ((1, 'cand'), (2, 'blood')):
                outputs = [good] * 3
                outputs[pos] = bad
                samples, failed = self.compare(outputs)
                self.assertEqual(set(failed), {role})
                self.assertFalse(any(samples.values()))

    def test_later_mismatch_invalidates_samples(self):
        good = (0, b'a\nb\n')
        # Three checks, three first-round timings, then candidate leads round two.
        samples, failed = self.compare([good] * 6 + [(0, b'b\n')], rounds=2)
        self.assertEqual(set(failed), {'cand'})
        self.assertFalse(any(samples.values()))

    def test_parallel_unordered_paths(self):
        good = (0, b'a\nb\n')
        samples, failed = self.compare([good, (0, b'b\na\n'), good] * 2, jobs=4)
        self.assertFalse(failed)
        self.assertEqual(samples, {'ref': [1.0], 'cand': [1.0], 'blood': [1.0]})


if __name__ == '__main__':
    unittest.main()
