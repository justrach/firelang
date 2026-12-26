"""Unit tests for the promotion decision. No compiler timings are collected."""
import json
import unittest

from tune_gate import assess
from tune_resident import same_work, shortlist, Variant


def trial(a=90, b=90):
    return {tool: {'clean': [500, 500], 'default': [100, 100], 'new': [a, b]}
            for tool in ('fgrep', 'fawk')}


class Search(unittest.TestCase):
    def test_shortlist_weights_projects_equally(self):
        modes = [Variant(), Variant(scan=True), Variant(emit=True)]
        totals = {'fdu': {'default': [100], 'scan': [80], 'emit': [99]},
                  'ffd': {'default': [1000], 'scan': [985], 'emit': [900]}}
        self.assertEqual(shortlist(totals, modes), Variant(scan=True))

    def test_counters(self):
        base = 'proofs 8 hits, 1 misses, 7 hits in memory, functions 1 hits, 0 misses, 0 skipped, front parsed=2 typed=1 proved=7'
        same_work('edit', {'default': base, 'scan': base})
        for altered in [base.replace('8 hits', '7 hits'), base.replace('typed=1', 'typed=2')]:
            with self.assertRaises(SystemExit):
                same_work('edit', {'default': base, 'scan': altered})
        with self.assertRaises(SystemExit):
            same_work('edit', {'default': 'proofs 1 hits, 2 misses'})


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
