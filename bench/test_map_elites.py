"""Exercise archive diversity and control selection without timing a compiler."""
from dataclasses import asdict
from pathlib import Path
from random import Random
import tempfile
import unittest
from unittest.mock import patch

from elite_report import write_report
from elite_search import CPU, BEHAVIOR, Variant, archive, describe, neighbors, offspring, seed
from resident_profile import SETTINGS
from tune_resident import compare, retain, select_elite


def sample(stock, candidate, misses, name='j4'):
    return dict(ms={'default': stock, name: candidate},
                counters={'default': f'proofs 25 hits, {misses} misses'})


class Archive(unittest.TestCase):
    def test_names(self):
        for name in SETTINGS:
            self.assertEqual(Variant.parse(name).name, name)
        with self.assertRaises(ValueError):
            Variant.parse('m0')
        self.assertIn(Variant.parse('j8-m16'), seed(Variant.parse('j8-m16')))

    def test_weight_and_behavior(self):
        # Order deliberately opposes the order by number of proof misses.
        logs = {'first': [sample(10, 15, 80), sample(100, 125, 20), sample(100, 50, 1)],
                'second': [sample(10, 15, 80), sample(500, 500, 1), sample(500, 500, 4)]}
        row = describe(Variant(jobs=4), Variant(), logs)
        self.assertAlmostEqual(row['quality'], (200 / 175) ** .5)
        self.assertAlmostEqual(row['light'], 2 ** .5)
        self.assertAlmostEqual(row['heavy'], .8 ** .5)
        self.assertEqual(row['cpu_band'], CPU[0])
        self.assertEqual(row['behavior_band'], BEHAVIOR[0])
        self.assertAlmostEqual(row['cold'], 2 / 3)
        self.assertAlmostEqual(row['worst'], .8)

    def test_cell_replacement(self):
        rows = [dict(name=name, quality=q, cpu_band=cpu, behavior_band=band)
                for name, q, cpu, band in [('j8', 1, CPU[1], BEHAVIOR[1]),
                                           ('j4', .8, CPU[0], BEHAVIOR[0]),
                                           ('scan-j8', 1.2, CPU[1], BEHAVIOR[1]),
                                           ('emit-j8', .9, CPU[1], BEHAVIOR[2])]]
        winners = archive(rows)
        self.assertEqual({w.name for w in winners}, {'j4', 'emit-j8', 'scan-j8'})
        self.assertEqual(select_elite(rows, Variant()).name, 'scan-j8')
        children = offspring(rows, Random(4), 6)
        self.assertEqual(children, offspring(rows, Random(4), 6))
        self.assertEqual(len(children), 6)
        self.assertEqual(set(children.values()), set(winners))
        for child, parent in children.items():
            self.assertNotIn(child.name, {r['name'] for r in rows})
            self.assertIn(child, neighbors(parent))
            self.assertEqual(sum(v != asdict(parent)[k] for k,v in asdict(child).items()), 1)
        self.assertIsNone(select_elite([rows[1]], Variant(jobs=4)))

    def test_previously_kept_setting_is_the_control(self):
        times = {'ffd': {'j8': [11], 'default': [12], 'clean': [50]}}
        paired = compare(times, Variant(jobs=8), Variant())
        self.assertEqual(paired['ffd']['default'], [11])
        self.assertEqual(paired['ffd']['challenger'], [12])

    @patch('resident_profile.signature', return_value='tested')
    @patch('resident_profile.load', return_value='j4')
    @patch('resident_profile.install')
    @patch('tune_resident.check_winner')
    def test_retention(self, verify, install, load, signature):
        def decide(accepted=True, keep=True):
            return retain({'accepted': accepted}, Variant(scan=True), Variant(jobs=4), 'tested', keep)
        self.assertEqual(decide(accepted=False), 'j4')
        verify.assert_not_called()
        self.assertEqual(decide(keep=False), 'j4')
        verify.side_effect = RuntimeError('incorrect object')
        with self.assertRaises(RuntimeError):
            decide()
        verify.side_effect = None
        load.return_value = 'j8'
        with self.assertRaises(SystemExit):
            decide()
        load.return_value = 'j4'
        signature.return_value = 'changed'
        with self.assertRaises(SystemExit):
            decide()
        install.assert_not_called()
        signature.return_value = 'tested'
        self.assertEqual(decide(), 'scan')
        install.assert_called_once_with('scan', 'j4', 'tested')

    def test_incomplete_and_unsafe_report_text(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder)
            write_report(report, {'host': '</script><img>'})
            self.assertNotIn('</script><img>', (report / 'index.html').read_text())
            with self.assertRaises(ValueError):
                write_report(report, {'bad': float('nan')})


if __name__ == '__main__':
    unittest.main()
