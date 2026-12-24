#!/usr/bin/env python3
"""What do the checks of a careful build cost? Time on the large cases, all builds in turns.

    checked.py DIR --seed N --json FILE      DIR holds LANG/TASK.EXT, as for grade.py

The builds are those of mutate.py: Rust also with overflow-checks=on, Zig also with ReleaseSafe. One
warmup and five timed runs, median. Only right answers count.
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

import toolchains as tc
from grade import cases, task_ids
from mutate import BUILDS, compile_


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('programs', type=Path)
    ap.add_argument('--seed', type=int, required=True)
    ap.add_argument('--runs', type=int, default=5)
    ap.add_argument('--json', type=Path, required=True)
    a = ap.parse_args()
    builds = [b for lang, bs in BUILDS.items() if (a.programs / lang).is_dir() for b in bs]
    ms: dict[str, dict[str, float]] = {}
    for task in task_ids(None):
        test = cases(task, a.seed, True, tc.ROOT / '.fire-build' / 'crucible' / 'cases')['perf']
        with tempfile.TemporaryDirectory(prefix='crucible-') as tmp:
            exe, took = {}, {b: [] for b in builds}
            for b in builds:
                lang = b.partition('+')[0]
                work = Path(tmp) / b
                work.mkdir()
                exe[b], why = compile_(b, (a.programs / lang / f'{task}.{tc.EXT[lang]}').read_text(), work)
                assert exe[b], f'{task} in {b}: {why}'
            for i in range(a.runs + 1):
                for b in builds:
                    t = time.perf_counter()
                    r = subprocess.run([exe[b]], input=test[0], capture_output=True)
                    t = time.perf_counter() - t
                    assert r.returncode == 0 and r.stdout == test[1], f'{task} in {b}: wrong answer'
                    if i:
                        took[b].append(t * 1000)
        ms[task] = {b: round(statistics.median(took[b]), 2) for b in builds}
        print(task, ms[task], flush=True)
    a.json.write_text(json.dumps({'seed': a.seed, 'runs': a.runs, 'versions': {b: tc.version(b.partition('+')[0]) for b in builds}, 'ms': ms}, indent=1) + '\n')


if __name__ == '__main__':
    main()
