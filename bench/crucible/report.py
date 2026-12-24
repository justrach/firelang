#!/usr/bin/env python3
"""Tables from the grades of a contest: report.py results/FOLDER

The folder holds MODEL.json (grade.py --json of the final programs), first/MODEL.json (the same
for the first program that each contestant tried) and attempts.json ({"MODEL-LANG": {TASK: [passed
the examples, ...]}}, one entry per attempt).
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

NAMES = {'fire': 'Fire', 'rust': 'Rust', 'zig': 'Zig', 'go': 'Go', 'rattle': 'Rattle', 'blood': 'Blood'}


def wilson(k: int, n: int) -> tuple[float, float]:
    """95% interval for k of n."""
    z, p = 1.959964, k / n
    mid, half = p + z * z / 2 / n, z * math.sqrt(p * (1 - p) / n + z * z / 4 / n / n)
    return max(0.0, mid - half) / (1 + z * z / n), (mid + half) / (1 + z * z / n)


def share(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    return f'{k}/{n} = {k / n:.0%} [{lo * 100:.0f}, {hi * 100:.0f}]'


def ms(x: float) -> str:
    return f'{x / 1000:.1f} s' if x >= 1000 else f'{x:.0f} ms' if x >= 10 else f'{x:.1f} ms'


def table(head: list[str], rows: list[list[str]]) -> None:
    print('|', ' | '.join(head), '|\n|' + '---|' * len(head))
    for r in rows:
        print('|', ' | '.join(r), '|')
    print()


def main() -> int:
    folder = Path(sys.argv[1])
    attempts = json.loads((folder / 'attempts.json').read_text())
    models = [m for m in ('small', 'medium', 'large') if (folder / f'{m}.json').exists()]
    final = {m: json.loads((folder / f'{m}.json').read_text()) for m in models}
    first = {m: json.loads((folder / 'first' / f'{m}.json').read_text()) for m in models}
    langs = list(dict.fromkeys(r['lang'] for r in final[models[0]]['rows']))
    tasks = final[models[0]]['tasks']
    row = {(m, r['lang'], r['task']): r for m in models for r in final[m]['rows']}
    row1 = {(m, r['lang'], r['task']): r for m in models for r in first[m]['rows']}
    new = [l for l in langs if f'{models[0]}-{l}' in attempts]      # the others are programs of an earlier round
    tries = {(m, l, t): attempts[f'{m}-{l}'][t] for m in models for l in new for t in tasks}

    def rate(pick, ms_=models, all_=True):
        return {l: share(sum(pick(m, l, t) for m in ms_ for t in tasks), len(ms_) * len(tasks)) if all_ or l in new else '–'
                for l in langs}

    def ok(r):
        return r['verdict'] == 'correct'

    print(f"Seed {final[models[0]]['seed']}, {len(tasks)} tasks, {len(models)} models.\n")
    rows = []
    for name, pick in (
            ('**solved**', lambda m, l, t: ok(row[m, l, t])),
            ('**first try**', lambda m, l, t: ok(row1[m, l, t])),
            ('**escaped**', lambda m, l, t: not ok(row[m, l, t]) and tries[m, l, t][-1]),
            ('**caught**', lambda m, l, t: not ok(row[m, l, t]) and not tries[m, l, t][-1])):
        rows.append([name, *rate(pick, all_=name == '**solved**').values()])
    for name, pick in (
            ('attempts until the examples pass, median (most)', lambda v: v.index(True) + 1 if True in v else len(v) + 1),
            ('all attempts, median (most)', len)):
        counts = {l: [pick(tries[m, l, t]) for m in models for t in tasks] for l in new}
        rows.append([name, *(f'{statistics.median(counts[l]):g} ({max(counts[l])})' if l in new else '–' for l in langs)])
    table(['', *(NAMES[l] for l in langs)], rows)

    print('Solved, by model:\n')
    table(['', *(NAMES[l] for l in langs)], [[m, *rate(lambda m, l, t: ok(row[m, l, t]), [m]).values()] for m in models])

    print('Not solved:\n')
    table(['model', 'language', 'task', 'what happened'], [
        [m, NAMES[l], t, 'too slow: more than 60 s on the large case' if r['verdict'] == 'slow' else
         f"wrong on {len(r['failed_cases'])} of {r['cases']} hidden cases" if r['failed_cases'] else 'wrong on the large case']
        for (m, l, t), r in row.items() if not ok(r)])

    print('Time on the large case, median of 5 runs. The last column is Fire divided by the fastest other language.\n')
    for m in models:
        rows, ratio = [], []
        for t in tasks:
            v = {l: row[m, l, t].get('perf_ms') if ok(row[m, l, t]) else None for l in langs}
            rest = [x for l, x in v.items() if l != 'fire' and x]
            q = v['fire'] / min(rest) if v.get('fire') and rest else None
            ratio += [q] if q else []
            rows.append([t, *(ms(x) if x else row[m, l, t]['verdict'] for l, x in v.items()), f'{q:.1f}×' if q else ''])
        print(f'{m} (median ratio {statistics.median(ratio):.1f}×):\n')
        table(['', *(NAMES[l] for l in langs), 'ratio'], rows)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
