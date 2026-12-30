"""Exercise the session monitor with mock macOS and Linux counters and a mock child."""
from io import StringIO
import json
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import mac_idle
import measure_macos as measure


class IdleTest(unittest.TestCase):
    def test_sample(self):
        header = 'cpu load average\nus sy id 1m 5m 15m\n'
        for repeat in ('', header):
            output = header + '0 0 100 4.60 6.77 2.53\n' + repeat + '4 3 93 5.22 3.81 2.64\n'
            with patch.object(mac_idle.sys, 'platform', 'darwin'), \
                    patch.object(mac_idle.subprocess, 'check_output', return_value=output) as call:
                self.assertEqual(mac_idle.sample(5), 93)
                self.assertEqual(call.call_args.args[0], ['/usr/sbin/iostat', '-C', '-n', '0', '-c', '2', '-w', '5'])

    def test_invalid_mac_interval(self):
        header = 'cpu load average\nus sy id 1m 5m 15m\n'
        first = header + '0 0 100 0 0 0\n'
        for invalid in ('', header, '0 0 101 0 0 0', '4 3 93 0 0', '4 3 93 0 0 0\n4 3 93 0 0 0'):
            with patch.object(mac_idle.sys, 'platform', 'darwin'), \
                    patch.object(mac_idle.subprocess, 'check_output', return_value=first + invalid), \
                    self.assertRaises(ValueError):
                mac_idle.sample(5)

    def test_linux_idle_excludes_wait_and_steal(self):
        rows = [StringIO('cpu 10 10 10 10 10 10 10 10 10 10\n'),
                StringIO('cpu 12 10 11 103 12 10 10 12 12 10\n')]
        with patch.object(mac_idle.sys, 'platform', 'linux'), patch.object(mac_idle.Path, 'open', side_effect=rows), \
                patch.object(mac_idle.time, 'sleep') as sleep:
            self.assertEqual(mac_idle.sample(5), 93)
            sleep.assert_called_once_with(5)

    def test_invalid_linux_interval(self):
        with patch.object(mac_idle.sys, 'platform', 'linux'), patch.object(mac_idle.time, 'sleep'), \
                patch.object(mac_idle, 'linux_ticks', return_value=[1] * 8), self.assertRaises(ValueError):
            mac_idle.sample(5)

    def run_session(self, values, code=0, *, attempts=2, watch=None, diagnose=False):
        args = SimpleNamespace(interval=5, samples=3, attempts=attempts, min_idle=90,
                               median_idle=95, command=['session'], verify_blood_dev=watch, diagnose_load=diagnose)
        log = StringIO()
        with patch.object(mac_idle, 'sample', side_effect=values), \
                patch.object(mac_idle.sys, 'stderr', StringIO()), \
                patch.object(mac_idle.subprocess, 'Popen') as start:
            child = start.return_value
            child.poll.side_effect = [None, code]
            child.wait.return_value = child.returncode = code
            status = mac_idle.monitor(args, log)
        events = [json.loads(line) for line in log.getvalue().splitlines()]
        self.events = events
        self.assertEqual([e['idle_pct'] for e in events if 'idle_pct' in e], values)
        return status, start.call_count, events[-1]

    def test_diagnostic_only_after_failed_windows(self):
        with patch.object(mac_idle.sys, 'platform', 'darwin'), \
                patch.object(mac_idle, 'mac_cpu_groups', return_value={'other': 12.5}) as snapshot:
            self.assertEqual(self.run_session([99] * 7, diagnose=True)[:2], (0, 1))
            self.assertEqual(self.run_session([30] * 6)[:2], (75, 0))
            snapshot.assert_not_called()
            self.assertEqual(self.run_session([50] * 3 + [99] * 3 + [0] * 4, diagnose=True)[:2], (75, 1))
        self.assertEqual(snapshot.call_count, 2)
        busy = [(self.events[i - 1]['phase'], e['phase'], e['window'], e['cpu_pct_per_core'])
                for i, e in enumerate(self.events) if e['event'] == 'busy']
        self.assertEqual(busy, [('before', 'before', 1, {'other': 12.5}),
                                ('after', 'after', 1, {'other': 12.5})])
        self.assertEqual(self.events[-1]['event'], 'summary')
        self.assertFalse(self.events[-1]['quiet_before_and_after'])

    def test_failed_postflight_diagnostic_preserves_failure(self):
        with patch.object(mac_idle.sys, 'platform', 'darwin'), \
                patch.object(mac_idle, 'mac_cpu_groups', return_value=None) as snapshot:
            status, launches, end = self.run_session([99] * 4 + [20] * 3, 2, diagnose=True)
        snapshot.assert_called_once_with()
        self.assertEqual((status, launches, end['exit'], end['quiet_before_and_after']), (2, 1, 2, False))
        self.assertIsNone(self.events[-2]['cpu_pct_per_core'])
        with patch.object(mac_idle.sys, 'platform', 'linux'), patch.object(mac_idle, 'mac_cpu_groups') as snapshot:
            self.assertEqual(self.run_session([99] * 4 + [20] * 3, diagnose=True)[:2], (75, 1))
            snapshot.assert_not_called()

    def test_diagnostic_never_reports_process_names(self):
        rows = '  80.0 mdworker_shared\n27.2 mds            \n 6.0 fseventsd      \n 3.0 private name\n'
        with patch.object(subprocess, 'check_output', return_value=rows) as ps:
            self.assertEqual(mac_idle.mac_cpu_groups(), {'indexing': 107.2, 'filesystem': 6.0, 'other': 3.0})
        self.assertEqual(ps.call_args.args[0], ['/bin/ps', '-A', '-o', 'pcpu=,ucomm='])
        for invalid in ('', 'bad', 'NaN mds', '-2 mds'):
            with patch.object(subprocess, 'check_output', return_value=invalid):
                self.assertIsNone(mac_idle.mac_cpu_groups())
        with patch.object(subprocess, 'check_output', side_effect=subprocess.TimeoutExpired('ps', 3)):
            self.assertIsNone(mac_idle.mac_cpu_groups())

    def test_busy_preflight(self):
        # First window fails minimum, second fails median.
        status, launches, end = self.run_session([89, 96, 97, 93, 94, 100])
        self.assertEqual((status, launches, end['event']), (75, 0, 'skipped'))

    def test_retries_only_before_launch(self):
        status, launches, end = self.run_session([89, 96, 97, 90, 95, 100, 3, 94, 95, 96])
        self.assertEqual((status, launches, end['quiet_before_and_after']), (0, 1, True))

    def test_noisy_postflight_preserves_child_failure(self):
        for child, expected in [(0, 75), (2, 2)]:
            status, launches, end = self.run_session([99, 99, 99, 40, 80, 99, 99], child)
            self.assertEqual((status, launches, end['quiet_before_and_after']), (expected, 1, False))

    def test_moved_while_busy_stops_before_launch(self):
        dev = measure.build_blood_dev
        folder = measure.Path('tmp/blood')
        with patch.object(dev, 'verify_dev', side_effect=dev.DevMoved('built A, live B')) as check:
            status, launches, end = self.run_session([10] * 12, attempts=40, watch=folder)
        check.assert_called_once_with(folder, announce=False)
        self.assertEqual((status, launches, end['event'], end['exit'], end['window'], end['reason']),
                         (76, 0, 'stale', 76, 4, 'built A, live B'))
        self.assertNotIn('start', [e['event'] for e in self.events])

    def test_busy_check_cannot_retry_a_launch(self):
        folder = measure.Path('tmp/blood')
        with patch.object(measure.build_blood_dev, 'verify_dev', return_value='a' * 40) as check:
            status, launches, end = self.run_session([20] * 12 + [98] * 3 + [5] + [70] * 3,
                                                     attempts=40, watch=folder)
        check.assert_called_once_with(folder, announce=False)
        self.assertEqual((status, launches, end['quiet_before_and_after']), (75, 1, False))
        self.assertEqual([(e['window'], e['commit']) for e in self.events if e['event'] == 'verified'],
                         [(4, 'a' * 40)])

    def test_busy_check_errors_are_fatal(self):
        with patch.object(measure.build_blood_dev, 'verify_dev', side_effect=SystemExit('lookup failed')), \
                self.assertRaisesRegex(SystemExit, 'lookup failed'):
            self.run_session([20] * 12, attempts=40, watch=measure.Path('tmp/blood'))

    def test_no_check_after_last_window_or_without_watch(self):
        with patch.object(measure.build_blood_dev, 'verify_dev') as check:
            for n, watch in ((4, measure.Path('tmp/blood')), (8, None)):
                status, launches, end = self.run_session([20] * (3 * n), attempts=n, watch=watch)
                self.assertEqual((status, launches, end['event']), (75, 0, 'skipped'))
            check.assert_not_called()


class ToolSessionTest(unittest.TestCase):
    fresh_suites = ('tools-primary', 'tools-grep-definitions', 'tools-complete')

    def prepare(self, suite):
        with patch.dict(measure.os.environ, RUNNER_TEMP='/tmp', FIRE_MEASURE_BLOOD_REF=measure.BLOOD), \
                patch.object(measure.Path, 'mkdir'), patch.object(measure.shutil, 'copyfile'), \
                patch.object(measure.build_blood_dev, 'verify_dev') as verify, \
                patch.object(measure, 'disclose') as disclose, patch.object(measure.subprocess, 'run') as run:
            run.return_value.returncode = 75
            rc = measure.tools(measure.Path('tmp'), measure.TOOL_SUITES[suite])
            self.assertEqual(rc, 75 if suite in self.fresh_suites else 1)
        if suite in self.fresh_suites:
            verify.assert_called_once_with(measure.Path('tmp/blood'))
        else:
            verify.assert_not_called()
        self.assertEqual(disclose.call_count, 5)
        return run.call_args_list

    def commands(self, suite):
        return [c.args[0] for c in self.prepare(suite) if 'bench/mac_idle.py' in c.args[0]]

    def test_prebuild_activity_keeps_all_observations(self):
        values = [7, 95, 86, 100, 90, 97]
        with TemporaryDirectory() as directory, patch.object(measure, 'OUT', measure.Path(directory)), \
                patch.object(mac_idle, 'sample', side_effect=values) as read, \
                patch.object(mac_idle, 'mac_cpu_groups', return_value=None):
            measure.prebuild_activity()
            self.assertEqual([call.args for call in read.call_args_list], [(5,)] * 6)
            self.assertEqual(json.loads((measure.OUT / 'prebuild.json').read_text()),
                             dict(source='iostat', interval=5, idle_pct=values, cpu_pct_per_core=None))

    def test_direct_source_still_checks_freshness_and_idle(self):
        with patch.dict(measure.os.environ, FIRE_MEASURE_MACOS_SOURCE='1'):
            for suite in self.fresh_suites:
                closed = []
                def build(out, ref, *, jobs, macos_source, shared_stage, cleanup):
                    self.assertEqual((out, ref, jobs, macos_source, shared_stage),
                                     (measure.Path('tmp/blood'), 'dev', 2, True, True))
                    cleanup.callback(closed.append, True)
                with self.subTest(suite=suite), patch.object(measure, 'prebuild_activity') as baseline, \
                        patch.object(measure.build_blood_dev, 'build', side_effect=build) as call:
                    idle = self.prepare(suite)[-1]
                    baseline.assert_called_once_with()
                    call.assert_called_once()
                    self.assertEqual(closed, [True])
                    self.assertIn('--verify-blood-dev', idle.args[0])
                    self.assertIn('--diagnose-load', idle.args[0])
            with self.assertRaisesRegex(SystemExit, 'tools-primary'):
                measure.tools(measure.Path('tmp'), 'held-4')

    def test_direct_staging_cleanup_on_failure(self):
        with TemporaryDirectory() as root, patch.object(subprocess, 'check_output', return_value=root + '\n'), \
                patch.object(measure, 'tools', side_effect=RuntimeError('failed build')) as tools:
            with self.assertRaisesRegex(RuntimeError, 'failed build'):
                measure.direct_tools('complete')
            work, = tools.call_args.args
            self.assertEqual(work.parent, measure.Path(root))
            self.assertFalse(work.exists())
        with patch.object(subprocess, 'check_output', return_value=''), self.assertRaises(SystemExit):
            measure.direct_tools('complete')

    def test_definitions_run_once(self):
        tmp = measure.Path('tmp')
        for code in (0, 1, 75, 76):
            with self.subTest(code=code), patch.object(measure.build_blood_dev, 'verify_dev') as verify, \
                    patch.object(subprocess, 'run', return_value=SimpleNamespace(returncode=code)) as run:
                self.assertEqual(measure.sample_verified(tmp, 'grep-definitions'), int(code != 0))
                verify.assert_called_once_with(tmp / 'blood')
                run.assert_called_once_with([*measure.PYTHON, 'bench/dropin/bench_normalized.py',
                                             '--corpus-root', tmp, '--split', 'held', '--candidate-dir',
                                             measure.FIRE_TOOLS, '--blood-dir', tmp / 'blood', '--locale', 'C',
                                             '--warmups', '2', '--rounds', '6', '--threads', '4',
                                             '--out', measure.OUT / 'grep-definitions.json',
                                             '--parallel-only', '--grep-definitions'])

    def test_primary_preparation(self):
        self.check_preparation('primary')

    def test_definitions_preparation(self):
        self.check_preparation('grep-definitions')

    def test_complete_preparation(self):
        self.check_preparation('complete')

    def check_preparation(self, name):
        calls = self.prepare(f'tools-{name}')
        self.assertEqual(len(calls), 13)  # five builds, five parity tests, fetch, build, one window
        scripts = [measure.Path(c.args[0][2]).name for c in calls if c.args[0][0] == measure.PYTHON[0]]
        self.assertEqual(scripts, ['test_fdu.py', 'test_ffd.py', 'bench_corpora.py', 'test_fgrep.py',
                                   'test_fjq.py', 'test_fawk.py', 'build_blood_dev.py', 'mac_idle.py'])
        self.assertEqual(calls[4].args[0], [*measure.PYTHON, 'bench/dropin/bench_corpora.py', 'fetch',
                                           '--root', measure.Path('tmp'), '--splits', 'held'])
        build, idle = calls[-2:]
        self.assertEqual(build.args[0], [*measure.PYTHON, 'bench/dropin/build_blood_dev.py',
                                         measure.Path('tmp/blood'), '--ref', 'dev', '--jobs', '2'])
        self.assertEqual(set(idle.kwargs['env']), {'PATH', 'HOME', 'TMPDIR'})
        self.assertEqual(idle.args[0], [*measure.PYTHON, 'bench/mac_idle.py', '--log',
                                         measure.OUT / f'{name}.idle.jsonl', '--min-idle', '90',
                                         '--median-idle', '95', '--attempts', '40', '--diagnose-load', '--verify-blood-dev',
                                         measure.Path('tmp/blood'), '--', *measure.PYTHON,
                                         measure.__file__, f'sample-{name}', measure.Path('tmp')])

    def test_stale_session_never_launches(self):
        for name in ('primary', 'grep-definitions', 'complete'):
            with self.subTest(name=name):
                self.check_stale(name)

    def check_stale(self, name):
        dev = measure.build_blood_dev
        with patch.object(subprocess, 'run') as run, patch.object(dev, 'verify_dev') as verify:
            verify.side_effect = dev.DevMoved('moved during setup')
            self.assertEqual(measure.sample_verified(measure.Path('tmp'), name), measure.STALE_BEFORE_LAUNCH)
            verify.assert_called_once_with(measure.Path('tmp/blood'))
            verify.side_effect = SystemExit('malformed receipt')
            with self.assertRaisesRegex(SystemExit, 'malformed receipt'):
                measure.sample_verified(measure.Path('tmp'), name)
            run.assert_not_called()

    def test_rebuilds_only_on_stale_before_launch(self):
        for label in ('primary', 'grep-definitions', 'complete'):
            with self.subTest(label=label):
                self.check_rebuilds(label)

    def check_rebuilds(self, label):
        stale = measure.STALE_BEFORE_LAUNCH
        # None means the build is already stale before any idle observations.
        for codes in ([stale, 0], [stale, 1], [stale, 75], [stale] * 4, [1], [75], [0],
                      [None, 0], [None, stale, 0], [stale, None, 75], [None] * 4, [None, None, stale, 0]):
            with self.subTest(codes=codes), TemporaryDirectory() as folder:
                tmp = measure.Path(folder)
                out = tmp / 'evidence'
                out.mkdir()
                builds = 0

                def build(work, ref, *, jobs):
                    nonlocal builds
                    self.assertEqual((ref, jobs), ('dev', 2))
                    builds += 1
                    (work / 'blood').mkdir()
                    (out / 'blood.json').write_text(str(builds))

                def verify(path):
                    self.assertEqual(path, tmp / 'blood')
                    self.assertTrue(path.is_dir())
                    if codes[builds - 1] is None:
                        raise measure.build_blood_dev.DevMoved(f'moved during build {builds}')

                def launch(name, cmd, *, first, attempt, verify_blood_dev):
                    self.assertTrue(first)
                    self.assertEqual(verify_blood_dev, tmp / 'blood')
                    self.assertEqual(name, label)
                    self.assertEqual(cmd, [measure.__file__, f'sample-{label}', tmp])
                    self.assertEqual(attempt, builds)
                    self.assertEqual(checked.call_count, builds)
                    self.assertIsNotNone(codes[attempt - 1])
                    with (out / f'{name}.idle.jsonl').open('x') as f:
                        f.write(str(attempt))
                    return codes[attempt - 1]

                with patch.object(measure, 'OUT', out), patch.object(measure.sys, 'stderr', StringIO()), \
                        patch.object(measure, 'fetch_held') as fetch, \
                        patch.object(measure.build_blood_dev, 'verify_dev', side_effect=verify) as checked, \
                        patch.object(measure, 'build_blood', build), patch.object(measure, 'session', launch):
                    self.assertEqual(measure.verified_session(tmp, label), stale if codes[-1] is None else codes[-1])
                    fetch.assert_not_called()
                self.assertEqual(checked.call_count, len(codes))
                self.assertEqual(builds, len(codes))
                for i in range(1, builds + 1):
                    receipt = out if i == len(codes) else out / f'stale-{i}'
                    self.assertEqual((receipt / 'blood.json').read_text(), str(i))
                    if codes[i - 1] is None:
                        self.assertEqual((receipt / 'before-idle.txt').read_text(), f'moved during build {i}\n')
                        self.assertFalse((receipt / f'{label}.idle.jsonl').exists())
                    else:
                        self.assertEqual((receipt / f'{label}.idle.jsonl').read_text(), str(i))
                        self.assertFalse((receipt / 'before-idle.txt').exists())

    def test_postbuild_lookup_failure_stops(self):
        with patch.object(measure, 'build_blood') as build, patch.object(measure, 'session') as launch, \
                patch.object(measure.build_blood_dev, 'verify_dev', side_effect=SystemExit('failed lookup')):
            with self.assertRaisesRegex(SystemExit, 'failed lookup'):
                measure.verified_session(measure.Path('tmp'), 'primary')
            build.assert_called_once_with(measure.Path('tmp'), 'dev', jobs=2)
            launch.assert_not_called()

    def test_primary_runs_both_once(self):
        for first, second in [(0, 0), (1, 0), (0, 1), (1, 1), (76, 0), (0, 76)]:
            results = [SimpleNamespace(returncode=rc) for rc in (first, second)]
            with patch.object(measure.build_blood_dev, 'verify_dev') as verify, \
                    patch.object(subprocess, 'run', side_effect=results) as run:
                self.assertEqual(measure.sample_verified(measure.Path('tmp'), 'primary'), int(bool(first or second)))
                verify.assert_called_once_with(measure.Path('tmp/blood'))
            fd, rest = [c.args[0] for c in run.call_args_list]
            base = [*measure.PYTHON, 'bench/dropin/bench_normalized.py', '--corpus-root', measure.Path('tmp'),
                    '--split', 'held', '--candidate-dir', measure.FIRE_TOOLS, '--blood-dir', measure.Path('tmp/blood'),
                    '--locale', 'C', '--warmups', '2', '--rounds', '6', '--threads']
            self.assertEqual(fd, [*base, '4', '--out', measure.OUT / 'primary-4.json', '--parallel-only', '--only', 'fd'])
            self.assertEqual(rest, [*base, '1', '--out', measure.OUT / 'primary-1.json',
                                    '--only', 'awk', '--only', 'jq', '--only', 'grep', '--only', 'du'])

    def test_complete_runs_every_report_once_even_after_exclusions(self):
        tmp = measure.Path('tmp')
        base = [*measure.PYTHON, 'bench/dropin/bench_normalized.py', '--corpus-root', tmp,
                '--split', 'held', '--candidate-dir', measure.FIRE_TOOLS, '--blood-dir', tmp / 'blood',
                '--locale', 'C', '--warmups', '2', '--rounds', '6', '--threads']
        expected = [
            [*base, '4', '--out', measure.OUT / 'held-4.json', '--parallel-only'],
            [*base, '1', '--out', measure.OUT / 'held-1.json'],
            [*base, '4', '--out', measure.OUT / 'grep-definitions.json', '--parallel-only', '--grep-definitions'],
            [*base, '1', '--out', measure.OUT / 'everyday-awk.json', '--everyday-awk'],
        ]
        for codes in ((0, 0, 0, 0), (1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 75, 0), (0, 0, 0, 76), (76, 1, 1, 1)):
            results = [SimpleNamespace(returncode=code) for code in codes]
            with self.subTest(codes=codes), patch.object(measure.build_blood_dev, 'verify_dev') as verify, \
                    patch.object(subprocess, 'run', side_effect=results) as run:
                self.assertEqual(measure.sample_verified(tmp, 'complete'), int(any(codes)))
                verify.assert_called_once_with(tmp / 'blood')
                self.assertEqual([c.args[0] for c in run.call_args_list], expected)

    def test_isolate_unlaunched_session(self):
        full = self.commands('tools')
        self.assertEqual([cmd[cmd.index('--out') + 1].stem for cmd in full],
                         ['held-1', 'held-4', 'everyday-awk', 'grep-definitions'])
        self.assertEqual([cmd[cmd.index('--attempts') + 1] for cmd in full], ['40', '10', '10', '10'])
        self.assertEqual(self.commands('tools-single'), [full[0]])
        four, = self.commands('tools-four')
        self.assertIn('--parallel-only', four)
        for flag, value in (('--threads', '4'), ('--min-idle', '90'), ('--median-idle', '95'),
                            ('--warmups', '2'), ('--rounds', '6')):
            self.assertEqual(four[four.index(flag) + 1], value)
        expected = full[1].copy()
        expected[expected.index('--attempts') + 1] = '40'
        self.assertEqual(four, expected)


if __name__ == '__main__':
    unittest.main()
