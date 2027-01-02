"""Exercise the comparison gate without reading any held-out queries."""
import hashlib
import io
import json
import os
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


def cases(jobs=1, split=None, *, flat_jq=False, everyday_awk=False, grep_definitions=False):
    refs = {t: t for t in ('awk', 'jq', 'rg', 'fd', 'du')}
    rows = bench.build_workloads(refs, Path('fire'), Path('blood'), jobs, ['file'], split,
                                 flat_jq=flat_jq, everyday_awk=everyday_awk, grep_definitions=grep_definitions)
    return {r['name']: r for r in rows}


class ComparisonTest(unittest.TestCase):
    def test_blood_hard_link_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root / 'bfd'
            exe.touch(mode=0o755)
            with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'bfd', '')):
                original = bench.inspect_blood_tools(root, {'fd'})['bfd']
                os.link(exe, root / 'second-name')
                linked = bench.inspect_blood_tools(root, {'fd'})['bfd']
            self.assertEqual(original['sha256'], linked['sha256'])
            self.assertEqual((original['nlink'], linked['nlink']), (1, 2))

    def test_shared_locale(self):
        self.assertEqual(bench.make_env(Path('home'))['LC_ALL'], 'C')
        env = bench.make_env(Path('home'), 'en_US.UTF-8')
        self.assertEqual((env['LANG'], env['LC_ALL']), ('en_US.UTF-8', 'en_US.UTF-8'))

    def test_sed_workloads(self):
        names = {'literal', 'range', 'delete', 'captures', 'translate', 'hold-branch', 'multiline'}
        for split in (None, 'dev'):
            self.assertFalse(any(k.startswith('sed-') for k in cases(split=split)))
            rows = bench.build_workloads({'sed': 'sed'}, Path('fire'), None, 1, split=split)
            self.assertEqual({r['name'] for r in rows}, {'sed-' + n for n in names})
            if split:
                self.assertEqual(len({r['ref_cmd'][-1] for r in rows}), len(rows))
            for row in rows:
                self.assertEqual((row['tool'], row['norm'], row['time_ref']), ('sed', 'bytes', True))
                self.assertFalse(bench.parallel_workload(row))
                self.assertIsNone(row['blood_cmd'])
                self.assertEqual(row['cand_cmd'], [str(Path('fire/fsed')), *row['ref_cmd'][1:]])

    def test_sed_options(self):
        base = ['bench', '--candidate-dir', 'fire']
        with patch.object(bench, 'run_benchmark') as run, patch.object(sys, 'stderr', io.StringIO()):
            for extra in (['--only', 'sed', '--threads', '4'], ['--only', 'sed', '--parallel-only'],
                          ['--only', 'fsed', '--blood-dir', 'blood'], ['--sed-reference', 'gsed'],
                          ['--only', 'sed', '--blood-dir', 'blood', '--sed-reference', '/usr/bin/sed'],
                          ['--only', 'sed', '--only', 'awk', '--blood-dir', 'blood', '--sed-reference', 'gsed']):
                with patch.object(sys, 'argv', base + extra), self.assertRaises(SystemExit):
                    bench.main()
            run.assert_not_called()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'gsed'
            argv = ['bench', '--only', 'sed', '--sed-reference', str(path), '--candidate-dir', directory]
            with patch.object(sys, 'argv', argv):
                with self.assertRaisesRegex(SystemExit, 'missing executable sed reference'):
                    bench.main()
                path.touch(mode=0o755)
                with self.assertRaisesRegex(SystemExit, 'missing executable candidate: .*fsed'):
                    bench.main()

    def test_sed_gnu_alias_and_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'dev').mkdir()
            (root / 'dev/manifest.json').write_text('{}')
            for name in ('sed', 'fsed'):
                (root / name).write_bytes(name.encode())
                (root / name).chmod(0o755)
            ref = root / 'gsed'
            ref.symlink_to(root / 'sed')
            calls = []

            def invoke(cmd, cwd, env):
                binary = Path(cmd[0])
                self.assertEqual(binary.name, 'gsed')
                calls.append((binary.resolve().name, cmd[1:]))
                return subprocess.CompletedProcess(cmd, 0, b'line\n', b''), 1.0

            report = root / 'report.json'
            argv = ['bench', '--only', 'fsed', '--candidate-dir', directory, '--sed-reference', str(ref),
                    '--split', 'dev', '--corpus-root', directory, '--rounds', '1', '--warmups', '0',
                    '--out', str(report)]
            with patch.object(sys, 'argv', argv), patch.object(sys, 'stdout', io.StringIO()), \
                    patch.object(bench, 'find_ref_tools', side_effect=AssertionError), \
                    patch.object(bench, 'time_cmd', invoke):
                bench.main()
            data = json.loads(report.read_text())
            self.assertEqual(data['references'], {'sed': str(ref)})
            self.assertEqual(data['reference_sha256'], {'sed': bench.sha256_bytes(b'sed')})
            self.assertEqual(data['candidate_sha256'], {'sed': bench.sha256_bytes(b'fsed')})
            self.assertEqual(data['threads'], 1)
            self.assertEqual(len(data['results']), 7)
            for i, row in enumerate(data['results']):
                self.assertEqual(row['candidate_name'], 'gsed')
                self.assertEqual(calls[4*i:4*i+4], [('sed', row['args']), ('fsed', row['args'])] * 2)
                self.assertEqual(row['cand_samples_ms'], [1.0])
                self.assertEqual(row['ref_samples_ms'], [1.0])
                self.assertNotIn('blood_samples_ms', row)

    def test_sed_blood_comparison(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'dev').mkdir()
            (root / 'dev/manifest.json').write_text('{}')
            for name in ('sed', 'fsed', 'bsed'):
                (root / name).write_bytes(name.encode())
                (root / name).chmod(0o755)
            ref = root / 'gsed'
            ref.symlink_to(root / 'sed')
            calls = []

            def invoke(cmd, cwd, env):
                calls.append((Path(cmd[0]).name, cmd[1:]))
                return subprocess.CompletedProcess(cmd, 0, b'line\n', b''), 1.0

            report = root / 'report.json'
            argv = ['bench', '--only', 'sed', '--candidate-dir', directory, '--blood-dir', directory,
                    '--sed-reference', str(ref), '--split', 'dev', '--corpus-root', directory,
                    '--rounds', '1', '--warmups', '0', '--out', str(report)]
            version = subprocess.CompletedProcess([], 0, 'bsed 0.1.0', '')
            with patch.object(sys, 'argv', argv), patch.object(sys, 'stdout', io.StringIO()), \
                    patch.object(subprocess, 'run', return_value=version), \
                    patch.object(bench, 'time_cmd', invoke):
                bench.main()
            data = json.loads(report.read_text())
            self.assertEqual(data['blood_binaries']['bsed']['sha256'], bench.sha256_bytes(b'bsed'))
            self.assertEqual(len(data['results']), 7)
            for i, row in enumerate(data['results']):
                self.assertEqual(calls[6*i:6*i+6], [(n, row['args']) for n in ('gsed', 'gsed', 'bsed')] * 2)
                self.assertEqual(row['blood_samples_ms'], [1.0])
        row = bench.build_workloads({'sed': 'gsed'}, Path('fire'), Path('blood'), 1, split='dev')[0]
        good = subprocess.CompletedProcess([], 0, b'one\n', b'')
        bad = subprocess.CompletedProcess([], 0, b'two\n', b'')
        with patch.object(bench, 'time_cmd', side_effect=[(good, 1.0), (good, 1.0), (bad, 1.0)]):
            samples, _, failures, _ = bench.measure(row, '.', {}, 0, 2)
        self.assertEqual(set(failures), {'blood'})
        self.assertFalse(any(samples.values()))

    def test_sed_parity_rejection(self):
        row = bench.build_workloads({'sed': 'sed'}, Path('fire'), None, 1)[0]
        good = subprocess.CompletedProcess([], 0, b'one\ttwo\n', b'')
        for code, data, err in [(1, good.stdout, b''), (0, b'one two\n', b''),
                                (0, good.stdout[:-1], b''), (0, good.stdout, b'error')]:
            bad = subprocess.CompletedProcess([], code, data, err)
            # Candidate fails at preflight or after both roles have recorded a sample.
            for before in (1, 4):
                replies = [(good, 1.0)] * before + [(bad, 1.0)]
                with patch.object(bench, 'time_cmd', side_effect=replies) as invoke:
                    samples, _, failures, want = bench.measure(row, '.', {}, 0, 2)
                self.assertEqual(invoke.call_count, len(replies))
                self.assertEqual(want, (0, bench.sha256_bytes(good.stdout)))
                self.assertEqual(set(failures), {'cand'})
                self.assertFalse(any(samples.values()))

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

    def test_everyday_awk_routing(self):
        self.assertFalse(any(k.startswith('awk-everyday-') for k in cases(split='dev')))
        with patch.dict(sys.modules, {'held_out': None, 'everyday_awk_held': None}):
            dev = cases(split='dev', everyday_awk=True)
        names = {'trim', 'difference', 'unique', 'first', 'regex', 'state'}
        self.assertEqual(set(dev), {'awk-everyday-' + n for n in names})
        for name, row in dev.items():
            self.assertEqual((row['tool'], row['norm'], row['time_ref']), ('awk', 'bytes', True))
            args = row['ref_cmd'][1:]
            files = [a for a in args if a.endswith(('.csv', '.tsv', '.txt', '.json', '.ndjson'))]
            self.assertEqual(len(files), len(set(files)), name)
            self.assertEqual(len(files), {'awk-everyday-difference': 2, 'awk-everyday-first': 3}.get(name, 1))
            for role in ('cand', 'blood'):
                self.assertEqual(row[role + '_cmd'][1:], args)
        stub = SimpleNamespace(CASES=[('stub', ['{ print $1 }', 'packages.tsv'])])
        with patch.dict(sys.modules, {'held_out': None, 'everyday_awk_dev': None, 'everyday_awk_held': stub}):
            self.assertEqual(set(cases(split='held', everyday_awk=True)), {'awk-everyday-stub'})

    def test_everyday_awk_options(self):
        base = ['bench', '--everyday-awk', '--candidate-dir', 'fire', '--blood-dir', 'blood']
        public = ['--corpus-root', 'data', '--split', 'dev']
        with patch.object(bench, 'run_benchmark') as run:
            for extra in ([], public + ['--threads', '2'], public + ['--only', 'jq'],
                          public + ['--parallel-only'], public + ['--flat-jq']):
                with patch.object(sys, 'argv', base + extra), patch.object(sys, 'stderr', io.StringIO()), self.assertRaises(SystemExit):
                    bench.main()
            run.assert_not_called()
            with patch.object(sys, 'argv', base + public):
                bench.main()
            self.assertEqual(run.call_args.args[0].only, ['awk'])

    def test_recursive_definitions(self):
        with patch.dict(sys.modules, {'held_out': None, 'grep_definitions_held': None}):
            rows = cases(4, 'dev', grep_definitions=True)
        self.assertEqual(len(rows), 4)
        self.assertTrue(rows.keys().isdisjoint(cases(4, 'dev')))
        for name, row in rows.items():
            self.assertTrue(bench.parallel_workload(row))
            self.assertEqual(row['norm'], 'bytes')
            for role in ('ref', 'cand', 'blood'):
                cmd = row[role + '_cmd']
                self.assertEqual(cmd[cmd.index('-j') + 1], '4')
                self.assertEqual(cmd[-4:], row['ref_cmd'][-4:])
                self.assertEqual(cmd[-4], '-l' if name.endswith('-list') else '-n')
                self.assertEqual(cmd[-1], 'tree')
        stub = SimpleNamespace(TERMS=[('example', 'def example(')])
        with patch.dict(sys.modules, {'held_out': None, 'grep_definitions_held': stub}):
            held = cases(4, 'held', grep_definitions=True)
        self.assertEqual(set(held), {'grep-definition-example-list', 'grep-definition-example-lines'})

    def test_definition_requires_output(self):
        row = next(iter(cases(4, 'dev', grep_definitions=True).values()))
        for code in (0, 1):
            result = subprocess.CompletedProcess([], code, b'', b'')
            with patch.object(bench, 'time_cmd', return_value=(result, 0.1)) as invoke:
                samples, _, failures, _ = bench.measure(row, '.', {}, 2, 6)
            self.assertEqual(invoke.call_count, 3)
            self.assertEqual(set(failures), {'ref', 'cand', 'blood'})
            self.assertFalse(any(samples.values()))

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

    def test_grep_lf_relation(self):
        relation = bench.grep_lf_relation
        self.assertEqual(relation(b'', b''), 'identical')
        self.assertEqual(relation(b'a\na\nb\n', b'b\na\na\n'), 'order-only')
        self.assertEqual(relation(b'a\na\nb\n', b'b\nb\na\n'), 'different')
        self.assertEqual(relation(b'a\nb\n', b'a\nb'), 'different')
        self.assertEqual(relation(b'a\nb', b'b\na'), 'different')
        self.assertEqual(relation(b'a\nb\nc', b'b\na\nc'), 'order-only')
        self.assertEqual(relation(b'a\rb\nc\n', b'b\ra\nc\n'), 'different')
        self.assertEqual(relation(b'\xff\n\nb\n', b'b\n\n\xff\n'), 'order-only')

    def test_parallel_reference_changes_after_preflight(self):
        row = cases(4, 'dev')['grep-tree-list']
        first, changed = b'a\nb\n', b'a\na\n'
        replies = iter([first, first, first, changed])

        def invoke(cmd, cwd, env):
            return subprocess.CompletedProcess(cmd, 0, next(replies), b''), 1.0

        outputs = {}
        with patch.object(bench, 'time_cmd', invoke):
            samples, status, failed, want = bench.measure(row, '.', {}, 0, 1, grep_outputs=outputs)
        self.assertEqual(set(failed), {'ref'})
        self.assertFalse(any(samples.values()))
        self.assertEqual(want, (0, bench.sha256_bytes(first)))
        self.assertEqual(status['ref']['sha256'], bench.sha256_bytes(changed))
        self.assertEqual(bench.grep_lf_relation(outputs['expected'], outputs['ref']), 'different')

    def test_recursive_grep_rejection(self):
        # Reverse two paths on the first parallel reference invocation.
        # Later serial agreement cannot recover the row or authorize a sort.
        good, other = b'a\nb\n', b'b\na\n'
        calls = []
        rows = [w for w in cases(4, 'dev').values() if w['name'].startswith('grep-tree-')]

        def timed(cmd, cwd, env):
            data = good if calls else other
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, data, b''), 1.0

        def untimed(cmd, **kwargs):
            self.assertEqual(len(calls), 9)  # failed preflight, then a full successful row
            return subprocess.CompletedProcess(cmd, 0, good, b'')

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'dev').mkdir()
            (root / 'dev/manifest.json').write_text('{}')
            report = root / 'report.json'
            binary = root / 'fgrep'
            binary.touch(mode=0o755)
            os.link(binary, root / 'second-name')
            argv = ['bench', '--only', 'grep', '--threads', '4', '--candidate-dir', directory,
                    '--blood-dir', directory, '--split', 'dev', '--corpus-root', directory,
                    '--rounds', '1', '--warmups', '0', '--out', str(report)]
            with patch.object(sys, 'argv', argv), patch.object(sys, 'stdout', io.StringIO()), \
                    patch.object(bench, 'find_ref_tools', return_value={}), \
                    patch.object(bench, 'inspect_blood_tools', return_value={}), \
                    patch.object(bench, 'build_workloads', return_value=rows), \
                    patch.object(bench, 'time_cmd', timed), \
                    patch.object(bench.platform, 'platform', return_value='test host'), \
                    patch.object(subprocess, 'run', side_effect=untimed) as probes, \
                    self.assertRaisesRegex(SystemExit, '1/2 workloads failed parity'):
                bench.main()
            data = json.loads(report.read_text())
            self.assertEqual(data['candidate_nlink'], {'grep': 2})
            failed, passed = data['results']
        self.assertNotIn('grep_output_checks', passed)
        for status in passed['status'].values():
            self.assertNotIn('lf_vs_preflight_ref', status)
        for role, status in failed['status'].items():
            self.assertEqual(status['lf_vs_preflight_ref'], 'identical' if role == 'ref' else 'order-only')
        self.assertEqual(set(failed['failed']), {'cand', 'blood'})
        self.assertEqual(failed['expected_sha256'], bench.sha256_bytes(other))
        self.assertIsNone(failed['ratio_vs_blood'])
        self.assertEqual(probes.call_count, 6)
        for i, role in enumerate(('ref', 'cand', 'blood')):
            self.assertEqual(failed[role + '_samples_ms'], [])
            self.assertEqual(passed[role + '_samples_ms'], [1.0])
            parallel = rows[0][role + '_cmd']
            serial = parallel.copy()
            serial[serial.index('-j') + 1] = '1'
            self.assertEqual(probes.call_args_list[2*i].args[0], parallel)
            self.assertEqual(probes.call_args_list[2*i+1].args[0], serial)
            for check in failed['grep_output_checks'][role].values():
                self.assertEqual(check, dict(exit=0, bytes=len(good), sha256=bench.sha256_bytes(good),
                                             stderr_bytes=0, lf_vs_preflight_ref='order-only'))

    def test_parallel_unordered_paths(self):
        good = (0, b'a\nb\n')
        samples, failed = self.compare([good, (0, b'b\na\n'), good] * 2, jobs=4)
        self.assertFalse(failed)
        self.assertEqual(samples, {'ref': [1.0], 'cand': [1.0], 'blood': [1.0]})


if __name__ == '__main__':
    unittest.main()
