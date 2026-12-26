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

    def run_session(self, values, code=0):
        args = SimpleNamespace(interval=5, samples=3, attempts=2, min_idle=90,
                               median_idle=95, command=['session'])
        log = StringIO()
        with patch.object(mac_idle, 'sample', side_effect=values), \
                patch.object(mac_idle.sys, 'stderr', StringIO()), \
                patch.object(mac_idle.subprocess, 'Popen') as start:
            child = start.return_value
            child.poll.side_effect = [None, code]
            child.wait.return_value = child.returncode = code
            status = mac_idle.monitor(args, log)
        events = [json.loads(line) for line in log.getvalue().splitlines()]
        self.assertEqual([e['idle_pct'] for e in events if 'idle_pct' in e], values)
        return status, start.call_count, events[-1]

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


class ToolSessionTest(unittest.TestCase):
    def prepare(self, suite):
        with patch.dict(measure.os.environ, RUNNER_TEMP='/tmp', FIRE_MEASURE_BLOOD_REF=measure.BLOOD), \
                patch.object(measure.Path, 'mkdir'), patch.object(measure.shutil, 'copyfile'), \
                patch.object(measure, 'disclose') as disclose, patch.object(measure.subprocess, 'run') as run:
            run.return_value.returncode = 75
            rc = measure.tools(measure.Path('tmp'), measure.TOOL_SUITES[suite])
            self.assertEqual(rc, 75 if suite == 'tools-primary' else 1)
        self.assertEqual(disclose.call_count, 5)
        return run.call_args_list

    def commands(self, suite):
        return [c.args[0] for c in self.prepare(suite) if 'bench/mac_idle.py' in c.args[0]]

    def test_primary_preparation(self):
        calls = self.prepare('tools-primary')
        self.assertEqual(len(calls), 13)  # five builds, five parity tests, fetch, build, one window
        fetch, build, idle = calls[-3:]
        self.assertIn('bench/dropin/bench_corpora.py', fetch.args[0])
        self.assertEqual(build.args[0], [*measure.PYTHON, 'bench/dropin/build_blood_dev.py',
                                         measure.Path('tmp/blood'), '--ref', 'dev'])
        self.assertEqual(set(idle.kwargs['env']), {'PATH', 'HOME', 'TMPDIR'})
        self.assertEqual(idle.args[0], [*measure.PYTHON, 'bench/mac_idle.py', '--log',
                                         measure.OUT / 'primary.idle.jsonl', '--min-idle', '90',
                                         '--median-idle', '95', '--attempts', '40', '--', *measure.PYTHON,
                                         measure.__file__, 'sample-primary', measure.Path('tmp')])

    def test_stale_primary_never_launches(self):
        dev = measure.build_blood_dev
        with patch.object(subprocess, 'run') as run, patch.object(dev, 'verify_dev') as verify:
            verify.side_effect = dev.DevMoved('moved during setup')
            self.assertEqual(measure.sample_primary(measure.Path('tmp')), measure.STALE_BEFORE_LAUNCH)
            verify.assert_called_once_with(measure.Path('tmp/blood'))
            verify.side_effect = SystemExit('malformed receipt')
            with self.assertRaisesRegex(SystemExit, 'malformed receipt'):
                measure.sample_primary(measure.Path('tmp'))
            run.assert_not_called()

    def test_primary_rebuilds_only_on_stale_before_launch(self):
        stale = measure.STALE_BEFORE_LAUNCH
        for codes in ([stale, 0], [stale, 1], [stale, 75], [stale, stale, stale], [1], [75], [0]):
            with self.subTest(codes=codes), TemporaryDirectory() as folder:
                tmp = measure.Path(folder)
                out = tmp / 'evidence'
                out.mkdir()
                attempts = []

                def build(work, ref):
                    self.assertEqual(ref, 'dev')
                    (work / 'blood').mkdir()
                    (out / 'blood.json').write_text(str(len(attempts) + 1))

                def launch(name, cmd, *, first, attempt):
                    self.assertTrue(first)
                    self.assertEqual(cmd[-1], tmp)
                    attempts.append(attempt)
                    self.assertEqual(attempt, len(attempts))
                    with (out / f'{name}.idle.jsonl').open('x') as f:
                        f.write(str(attempt))
                    return codes[attempt - 1]

                with patch.object(measure, 'OUT', out), patch.object(measure, 'fetch_held') as fetch, \
                        patch.object(measure, 'build_blood', build), patch.object(measure, 'session', launch):
                    self.assertEqual(measure.primary(tmp), codes[-1])
                    fetch.assert_called_once_with(tmp)
                self.assertEqual(len(attempts), len(codes))
                for i in attempts:
                    receipt = out if i == len(codes) else out / f'stale-{i}'
                    for filename in ('blood.json', 'primary.idle.jsonl'):
                        self.assertEqual((receipt / filename).read_text(), str(i))

    def test_primary_runs_both_once(self):
        for first, second in [(0, 0), (1, 0), (0, 1), (1, 1), (76, 0), (0, 76)]:
            results = [SimpleNamespace(returncode=rc) for rc in (first, second)]
            with patch.object(measure.build_blood_dev, 'verify_dev') as verify, \
                    patch.object(subprocess, 'run', side_effect=results) as run:
                self.assertEqual(measure.sample_primary(measure.Path('tmp')), int(bool(first or second)))
                verify.assert_called_once_with(measure.Path('tmp/blood'))
            fd, rest = [c.args[0] for c in run.call_args_list]
            base = [*measure.PYTHON, 'bench/dropin/bench_normalized.py', '--corpus-root', measure.Path('tmp'),
                    '--split', 'held', '--candidate-dir', measure.FIRE_TOOLS, '--blood-dir', measure.Path('tmp/blood'),
                    '--locale', 'C', '--warmups', '2', '--rounds', '6', '--threads']
            self.assertEqual(fd, [*base, '4', '--out', measure.OUT / 'primary-4.json', '--parallel-only', '--only', 'fd'])
            self.assertEqual(rest, [*base, '1', '--out', measure.OUT / 'primary-1.json',
                                    '--only', 'awk', '--only', 'jq', '--only', 'grep', '--only', 'du'])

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
