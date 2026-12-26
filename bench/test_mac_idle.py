"""Exercise the session monitor with mock macOS and Linux counters and a mock child."""
from io import StringIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import mac_idle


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


if __name__ == '__main__':
    unittest.main()
