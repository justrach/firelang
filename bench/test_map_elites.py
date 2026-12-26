"""Exercise archive diversity and control selection without timing a compiler."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from itertools import product
import os
from pathlib import Path
from random import Random
import sys
import tempfile
import unittest
from unittest.mock import patch

from elite_report import write_report
from elite_search import CPU, BEHAVIOR, Variant, archive, describe, neighbors, offspring, seed
from resident_profile import FEATURES, LIVE_FEATURES, SETTINGS, THRESHOLDS, setting_name
from tune_resident import compare, prior_signature, retain, select_elite


def sample(stock, candidate, misses, name='j4'):
    return dict(ms={'default': stock, name: candidate},
                counters={'default': f'proofs 25 hits, {misses} misses'})


def round_trip_masks(prefix):
    # Partition on the high bits only. Each mask still goes through the
    # complete settings parser and back through the canonical formatter.
    checked = 0
    for suffix in product((False, True), repeat=len(FEATURES) - len(prefix)):
        name = setting_name(prefix + suffix, 8, 4)
        if Variant.parse(name).name != name:
            raise AssertionError(name)
        checked += 1
    return checked


class Masks(unittest.TestCase):
    prefix = ()

    def test_round_trip(self):
        jobs = min(16, len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else os.cpu_count() or 1)
        remaining = len(FEATURES) - len(self.prefix)
        bits = min(6, len(FEATURES)) - len(self.prefix)
        prefixes = (self.prefix + p for p in product((False, True), repeat=bits))
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            self.assertEqual(sum(pool.map(round_trip_masks, prefixes)), 2 ** remaining)


class Archive(unittest.TestCase):
    def test_names(self):
        # Check every numeric suffix independently of the feature masks.
        # Neither the parser nor the launcher should materialize the grid.
        self.assertEqual(len(SETTINGS), 2 ** len(FEATURES) * 17 * (1 + len(THRESHOLDS)))
        for jobs, threshold in product(range(17), (0, *THRESHOLDS)):
            for bit in (False, True):
                name = setting_name((bit,) * len(FEATURES), jobs, threshold)
                self.assertEqual(Variant.parse(name).name, name)
        with self.assertRaises(ValueError):
            Variant.parse('m0')
        self.assertIn(Variant.parse('j8-m16'), seed(Variant.parse('j8-m16')))
        combined = Variant.parse('names-span')
        for option in (Variant(names=True), Variant(span=True)):
            self.assertIn(option, seed(Variant()))
            self.assertIn(combined, neighbors(option))

    @patch('elite_search.driver')
    @patch('elite_search.overlay')
    @patch('elite_search.ACTIVE_FEATURES', LIVE_FEATURES)
    @patch.dict(os.environ, FIRE_LIVE_LINK='1', FIRE_LIVE_SOLVER_STATS='1')
    def test_live_switches(self, overlay, driver):
        control = Variant(names=True)
        for name in LIVE_FEATURES:
            variant = Variant.parse('names-' + name)
            self.assertIn(variant, seed(control))
            self.assertIn(control, neighbors(variant))
            _, env = variant.setup(Path('checkout'))
            self.assertEqual({k: v for k, v in env.items() if k.startswith('FIRE_LIVE_')},
                             {'FIRE_LIVE_' + name.upper(): '1'})
        combined = Variant.parse('names-solver-proofs-link')
        self.assertIn(Variant.parse('names-solver-link'), neighbors(combined))
        self.assertIn(control, seed(Variant.parse('names-link')))
        with patch('elite_search.ACTIVE_FEATURES', ('solver', 'proofs')):
            self.assertFalse(any(v.link for v in (*seed(control), *neighbors(control))))

    def test_extended_settings(self):
        for key in ('keys', 'slice', 'front', 'arena'):
            v = Variant.parse('names-' + key)
            self.assertIn(v, seed(Variant(names=True)))
            self.assertIn(Variant(names=True), neighbors(v))
        for invalid in ('keys-keys', 'arena-front', 'front-j2-keys', 'slice-m64', 'j7-m04'):
            self.assertNotIn(invalid, SETTINGS)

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

    @patch('resident_profile.signature', return_value='old')
    @patch('resident_profile.load', return_value='names')
    def test_baseline(self, load, signature):
        from build_edits import ROOT
        v = Variant(names=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            compiler = root / '.fire-build/firec'
            compiler.parent.mkdir()
            compiler.write_bytes(b'different')
            with self.assertRaises(SystemExit):
                prior_signature(root, v)
            compiler.write_bytes((ROOT / '.fire-build/firec').read_bytes())
            self.assertEqual(prior_signature(root, v), 'old')
            with self.assertRaises(SystemExit):
                prior_signature(root, Variant())
            with patch('elite_search.driver') as driver, patch('elite_search.overlay') as overlay:
                v.setup(root / 'scratch', root)
                driver.assert_called_once_with(root, root / 'scratch')
                overlay.assert_called_once_with('names', root / 'scratch/bootstrap/live', root)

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
    # CI splits the masks by two high bits. With no prefix, check all masks.
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument('--prefix', choices=('00', '01', '10', '11'))
    args, tests = parser.parse_known_args()
    if args.prefix:
        Masks.prefix = tuple(bit == '1' for bit in args.prefix)
    unittest.main(argv=[sys.argv[0], *tests])
