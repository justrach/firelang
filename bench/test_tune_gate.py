"""Unit tests for the promotion decision. No compiler timings are collected."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tune_gate import assess
from tune_resident import PROBE, Variant, replay, same_work


def trial(a=90, b=90):
    return {tool: {'clean': [500, 500], 'default': [100, 100], 'new': [a, b]}
            for tool in ('fgrep', 'fawk')}


class Search(unittest.TestCase):
    def test_counters(self):
        base = 'proofs 8 hits, 1 misses, 7 hits in memory, functions 1 hits, 0 misses, 0 skipped, front parsed=2 typed=1 proved=7'
        same_work('edit', {'default': base, 'scan': base})
        for altered in [base.replace('8 hits', '7 hits'), base.replace('typed=1', 'typed=2')]:
            with self.assertRaises(SystemExit):
                same_work('edit', {'default': base, 'scan': altered})
        with self.assertRaises(SystemExit):
            same_work('edit', {'default': 'proofs 1 hits, 2 misses'})


class Rejection(unittest.TestCase):
    def run_replay(self, report, counts=False, binary=False):
        errors = ('function cache: hits=2 misses=1 skipped=3\n'
                  'proof cache: hits=4 misses=1\n'
                  'resident proofs: hits=2\n'
                  'front cache: parsed=2 typed=1 proved=3\n')
        cases = {'ffd': [('start', b'initial'), ('revision', b'edit')]}

        def request(target):
            data = (target.parent / 'program.fire').read_bytes()
            if data == PROBE.replace(b'x + 1', b'x + 2'):
                return 'failed\n', 1, 'cannot prove postcondition'
            changed = target.name == 'scan' and data == b'edit'
            target.write_bytes(b'other' if changed and binary else b'good')
            log = errors.replace('typed=1', 'typed=0') if changed and counts else errors
            return 'built\n', 1, log

        with (redirect_stdout(StringIO()),
              patch.object(Variant, 'setup', return_value=('fire', {})),
              patch('tune_resident.resident_session', side_effect=lambda cmd, *_: nullcontext(cmd[-1])),
              patch('tune_resident.clean_build', return_value=(b'good', 2)),
              patch('tune_resident.request', side_effect=request)):
            replay(report, cases, ['ffd'], [Variant(), Variant(scan=True)], generation=4, trial=2)

    def test_rejected_edit_records_both_comparisons(self):
        for counts, binary in [(True, False), (False, True), (True, True)]:
            with self.subTest(counts=counts, binary=binary), tempfile.TemporaryDirectory() as tmp:
                report = Path(tmp)
                gate = 'cache counts differ for scan' if counts else 'scan differs from the fresh build'
                with self.assertRaisesRegex(SystemExit, gate) as error:
                    self.run_replay(report, counts, binary)
                row = json.loads((report / 'rejection.json').read_text())
                self.assertEqual(row['error'], str(error.exception))
                self.assertEqual((row['tool'], row['revision'], row['generation'], row['trial']),
                                 ('ffd', 'revision', 4, 2))
                self.assertFalse(row['warmup'])
                self.assertEqual(row['source'], sha256(b'edit').hexdigest())
                self.assertEqual(row['order'], ['default', 'scan', 'clean'])
                self.assertEqual(set(row['counters']), {'default', 'scan'})
                self.assertIn('typed=1', row['counters']['default'])
                self.assertIn('typed=0' if counts else 'typed=1', row['counters']['scan'])
                good = sha256(b'good').hexdigest()
                self.assertEqual(row['executables'], {'clean': good, 'default': good,
                                                       'scan': sha256(b'other').hexdigest() if binary else good})
                self.assertEqual(row['counter_mismatches'], ['scan'] if counts else [])
                self.assertEqual(row['executable_mismatches'], ['scan'] if binary else [])
                self.assertNotIn('ms', row)
                self.assertEqual(json.loads((report / 'samples.jsonl').read_text())['revision'], 'start')

    def test_report_write_failure_preserves_gate(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(StringIO()) as errors:
            report = Path(tmp)
            (report / 'rejection.json').mkdir()
            with self.assertRaisesRegex(SystemExit, 'cache counts differ'):
                self.run_replay(report, counts=True, binary=True)
            self.assertIn('Could not record rejected revision', errors.getvalue())

    def test_valid_replay_keeps_sample_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp)
            self.run_replay(report)
            self.assertFalse((report / 'rejection.json').exists())
            start, edit, probe = map(json.loads, (report / 'samples.jsonl').read_text().splitlines())
            self.assertTrue(start['warmup'])
            self.assertEqual(set(edit), {'revision', 'warmup', 'order', 'ms', 'counters',
                                          'source', 'executable', 'generation', 'trial', 'tool'})
            self.assertEqual(edit['executable'], sha256(b'good').hexdigest())
            self.assertEqual(probe['mutation_passed'], ['default', 'scan'])


class Promotion(unittest.TestCase):
    def setUp(self):
        self.screen = {tool: {'clean': [500], 'default': [100], 'new': [95], 'other': [110]}
                       for tool in ('fdu', 'ffd')}
        self.trials = [trial() for _ in range(3)]

    def decision(self):
        return assess(self.screen, self.trials, 'new')

    def test_median_of_each_edit(self):
        self.trials = [trial(80, 95), trial(90, 80), trial(110, 1000)]
        result = self.decision()
        self.assertTrue(result['accepted'], result)
        self.assertEqual(result['round_wins'], 2)
        self.assertEqual(result['edit_wins'], 4)
        self.assertEqual(result['candidate_ms'], 370)
        self.assertEqual(result['per_tool']['fgrep']['candidate_ms'], 185)
        self.assertAlmostEqual(result['speedup'], 400 / 370)
        self.assertAlmostEqual(result['clean_speedup'], 2000 / 370)
        json.dumps(result, allow_nan=False)

    def test_development_tie(self):
        self.screen['ffd']['new'] = [105]
        self.assertFalse(self.decision()['accepted'])

    def test_material_gain_required(self):
        self.trials = [trial(97, 97)] * 3
        self.assertTrue(self.decision()['accepted'])
        self.trials = [trial(97, 98)] * 3
        self.assertFalse(self.decision()['accepted'])

    def test_one_workload_cannot_hide_a_regression(self):
        for row in self.trials:
            row['fawk']['new'] = [99, 103]
        self.assertTrue(self.decision()['accepted'])
        self.trials[0]['fawk']['new'][1] = self.trials[1]['fawk']['new'][1] = 104
        self.assertFalse(self.decision()['accepted'])

    def test_edit_ties_do_not_count(self):
        self.trials = [trial(80, 100)] * 3
        self.assertFalse(self.decision()['accepted'])

    def test_noise_and_round_ties(self):
        self.trials = [trial(80, 80), trial(90, 90), trial(130, 130)]
        result = self.decision()
        self.assertEqual(result['round_wins'], 2)
        self.assertFalse(result['accepted'])
        self.trials = [trial(), trial(), trial(100, 100), trial(100, 100)]
        self.assertFalse(self.decision()['accepted'])

    def test_bad_times(self):
        for bad in (0, -1, None, '1', True, float('nan'), float('inf'), 10**500):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.trials[0]['fgrep']['clean'][0] = bad
                self.decision()

    def test_incomplete_or_changing_inputs(self):
        for candidate in ('default', 'clean', 'missing', ''):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                assess(self.screen, self.trials, candidate)
        for invalid in (self.trials[:2], [trial(), trial(), {}],
                        [trial(), trial(), dict(trial(), fawk={'clean': []})]):
            with self.assertRaises(ValueError):
                assess(self.screen, invalid, 'new')
        for series in self.trials[0]['fgrep'].values():
            series.pop()
        with self.assertRaises(ValueError):
            self.decision()
        self.trials[0] = trial()
        self.trials[0]['fgrep']['new'].pop()
        with self.assertRaises(ValueError):
            self.decision()

    def test_no_second_finalist(self):
        self.trials[0]['fgrep']['other'] = [30, 40]
        with self.assertRaises(ValueError):
            self.decision()


if __name__ == '__main__':
    unittest.main()
