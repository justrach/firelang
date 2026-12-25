"""Exercise the comparison gate without reading any held-out queries."""
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import bench_normalized as bench


def cases(jobs=1, split=None):
    refs = {t: t for t in ('awk', 'jq', 'rg', 'fd', 'du')}
    rows = bench.build_workloads(refs, Path('fire'), Path('blood'), jobs, ['file'], split)
    return {r['name']: r for r in rows}


class ComparisonTest(unittest.TestCase):
    def test_shared_locale(self):
        self.assertEqual(bench.make_env(Path('home'))['LC_ALL'], 'C')
        env = bench.make_env(Path('home'), 'en_US.UTF-8')
        self.assertEqual((env['LANG'], env['LC_ALL']), ('en_US.UTF-8', 'en_US.UTF-8'))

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
