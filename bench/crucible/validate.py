#!/usr/bin/env python3
"""Check the benchmark itself. For every task and several seeds:

* the examples in spec.md are the public cases, and ref.py gives their outputs,
* gen.py is deterministic and gives different hidden cases for different seeds,
* every mutant applies to exactly one place in ref.py and fails at least one hidden case,
* optionally (--solutions DIR), independent programs DIR/TASK/blind.EXT agree with ref.py.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import grade
import toolchains as tc


def output(script: Path, data: bytes, timeout: float) -> bytes | None:
    """None when the program crashes or hangs, which counts as a wrong answer."""
    try:
        r = subprocess.run([sys.executable, '-I', str(script)], input=data, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None
    return r.stdout if r.returncode == 0 else None


def check(task: str, seeds: list[int], solutions: Path | None, work: Path) -> tuple[list[str], str]:
    folder = grade.TASKS / task
    bad: list[str] = []
    spec = (folder / 'spec.md').read_text(encoding='ascii')
    public = json.loads(grade.python(folder / 'gen.py', 'public'))
    for name, text in public:
        if text not in spec:
            bad.append(f'public case {name} is not in spec.md')
        want = grade.python(folder / 'ref.py', stdin=text.encode('latin-1')).decode('latin-1')
        if want not in spec:
            bad.append(f'the output of public case {name} is not in spec.md')

    tests = {}
    for seed in seeds:
        first = grade.python(folder / 'gen.py', 'hidden', str(seed))
        if first != grade.python(folder / 'gen.py', 'hidden', str(seed)):
            bad.append(f'gen.py is not deterministic for seed {seed}')
        tests[seed] = [(n, t.encode('latin-1')) for n, t in json.loads(first)]
    if len({repr(t) for t in tests.values()}) != len(seeds):
        bad.append('two seeds give the same hidden cases')
    want = {s: [grade.python(folder / 'ref.py', stdin=d) for _, d in t] for s, t in tests.items()}

    source = (folder / 'ref.py').read_text(encoding='utf-8')
    mutants = json.loads((folder / 'mutants.json').read_text(encoding='utf-8'))
    fewest = None
    for m in mutants:
        if source.count(m['old']) != 1:
            bad.append(f"mutant {m['name']} matches {source.count(m['old'])} places")
            continue
        path = work / f'{task}-mutant.py'
        path.write_text(source.replace(m['old'], m['new']), encoding='utf-8')
        for s, t in tests.items():
            kills = sum(output(path, d, 60) != w for (_, d), w in zip(t, want[s]))
            fewest = kills if fewest is None else min(fewest, kills)
            if not kills:
                bad.append(f"mutant {m['name']} survives seed {s}")

    note = 'no independent program'
    found = [p for e in ('rs', 'zig', 'go') if solutions for p in [solutions / task / f'blind.{e}'] if p.exists()]
    for p in found[:1]:
        lang = {v: k for k, v in tc.EXT.items() if k != 'rattle'}[p.suffix[1:]]
        exe = work / f'{task}-blind'
        ok, text = tc.build(lang, p, exe)
        if not ok:
            bad.append(f'independent {lang} program does not build: {text[-300:]}')
            continue
        wrong = [n for s, t in tests.items() for (n, d), w in zip(t, want[s])
                 if grade.run(exe, d, 30)[::2] != ('ok', w)]
        if wrong:
            bad.append(f'independent {lang} program differs on {len(wrong)} cases, first {wrong[0]}')
        note = f'independent {lang} program agrees' if not wrong else 'independent program DIFFERS'
    n = sum(map(len, tests.values()))
    return bad, f'{n} cases, {len(mutants)} mutants (fewest kills {fewest}), {note}'


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--task', action='append')
    ap.add_argument('--seeds', default='1,2,3')
    ap.add_argument('--solutions', type=Path)
    ap.add_argument('--jobs', type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = ap.parse_args()
    ids = grade.task_ids(args.task)
    seeds = [int(s) for s in args.seeds.split(',')]
    failed = 0
    with tempfile.TemporaryDirectory(prefix='crucible-validate-') as tmp, ThreadPoolExecutor(args.jobs) as pool:
        for task, (bad, note) in zip(ids, pool.map(lambda t: check(t, seeds, args.solutions, Path(tmp)), ids)):
            print(('FAIL' if bad else 'ok').ljust(5), task.ljust(18), note, flush=True)
            for line in bad:
                print('       ' + line)
            failed += bool(bad)
    print(f'{len(ids) - failed} of {len(ids)} tasks valid')
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
