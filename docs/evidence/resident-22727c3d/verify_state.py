#!/usr/bin/env python3
"""Check source identity and recompute the Mac edit comparison, without compiling."""
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from statistics import median
import subprocess

HERE = Path(__file__).resolve().parent
MODES = ['clean', 'matched', 'default', 'control', 'both']
LABELS = ['Fresh, automatic', 'Fresh, eight workers', 'Stock resident', 'Retained', 'State, both changes']
ENDS = {'ffd': '79f97a0fddd9', 'fdu': 'ca86c1cb942c'}


def git(*args):
    return subprocess.check_output(['git', '-C', HERE, *args])


def check(project, sample):
    path = f'examples/tools/pure/{project}.fire'
    history = git('log', '--no-merges', '--format=%H', '-4', ENDS[project], '--', ':(top)' + path)
    commits = list(reversed(history.decode().splitlines()))
    assert len(commits) == len(sample['cases']) == 4
    assert sample['mutation_passed'] == [MODES[2:]] * 5
    assert len({case['source'] for case in sample['cases']}) == 4
    for i, (rev, case) in enumerate(zip(commits, sample['cases'])):
        assert case['revision'] == rev[:12]
        assert case['source'] == sha256(git('show', f'{rev}:{path}')).hexdigest()
        assert re.fullmatch(r'[0-9a-f]{64}', case['executable'])
        assert 'proofs ' in case['counters'] and 'functions ' in case['counters']
        assert len(case['ms']) == 5
        for n, row in enumerate(case['ms']):
            pivot = (i + n) % len(MODES)
            order = MODES[pivot:] + MODES[:pivot]
            if n % 2:
                order.reverse()
            assert list(row) == order
            assert all(math.isfinite(v) and v > 0 for v in row.values())


def cost(cases, mode, omit=None):
    return sum(median(row[mode] for i, row in enumerate(case['ms']) if i != omit)
               for case in cases)


def main():
    if not __debug__:
        raise SystemExit('Run without -O to enable the checks.')
    data = json.loads((HERE / 'state-edits.json').read_text())
    assert data['modes'] == MODES and data['rounds'] == 5
    assert data['settings']['both'] == ['WORD_FIRST=1', 'PHASE=2']
    assert data['histories'].keys() == ENDS.keys()
    edits, full = [], []
    for project, sample in data['histories'].items():
        check(project, sample)
        cases = sample['cases']
        full.extend(cases)
        edits.extend(cases[1:])
        wins = sum(r['both'] < r['control'] for c in cases[1:] for r in c['ms'])
        saved = 100 * (1 - cost(cases[1:], 'both') / cost(cases[1:], 'control'))
        print(f'{project} saved {saved:+.2f}%, {wins}/15 paired wins')
    print()
    print('| Mode | Six edits (ms) | vs automatic | vs matched | Including first builds (ms) | vs automatic including first builds |')
    print('|---|---:|---:|---:|---:|---:|')
    auto, matched = (cost(edits, mode) for mode in MODES[:2])
    for mode, label in zip(MODES, LABELS):
        t, all_t = cost(edits, mode), cost(full, mode)
        print(f'| {label} | {t:.2f} | {auto/t:.2f}× | {matched/t:.2f}× | {all_t:.2f} | {cost(full, "clean")/all_t:.2f}× |')
    print(f'\nThe 50× budget is {min(auto, matched)/50:.2f} ms for the six edits.')

    ranges = [cost(edits, 'clean', i) / cost(edits, 'control', i) for i in range(5)]
    losses = [100 * (cost(edits, 'both', i) / cost(edits, 'control', i) - 1) for i in range(5)]
    print(f'Without one round, retained vs automatic was {min(ranges):.2f}× to {max(ranges):.2f}×.')
    print(f'State slowdown ranged from {min(losses):.2f}% to {max(losses):.2f}%.')


if __name__ == '__main__':
    main()
