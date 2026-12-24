#!/usr/bin/env python3
"""Time the One Billion Row Challenge in Fire against the C, Rust and Blood programs of Blood's repository.

    python3 -B bench/1brc/run.py --blood PATH/TO/blood [--rows 100000000] [--runs 5] [--json FILE]

Needs clang, rustc and blood. All four get the same file, made by the generator of that repository.
They take turns, one warmup and then --runs timed runs. Reported are the medians of the elapsed time
and of the processor time, on all processors and on one. Every output must be the same as C's.
"""
import argparse
import json
import os
import resource
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / '.fire-build' / '1brc'


def build(src: Path) -> dict[str, Path]:
    exe = {k: BUILD / k for k in ('Fire', 'C', 'Rust', 'Blood')}
    pkg = BUILD / 'pkg'
    pkg.mkdir(parents=True, exist_ok=True)
    for f in ('blood_1brc.blood', 'package.blood'):
        shutil.copy(src / f, pkg)
    # The commands that the files themselves give.
    for cmd, cwd in (
        ([ROOT / 'firec', 'build', '--release', ROOT / 'bench/1brc/1brc.fire', '-o', exe['Fire']], ROOT),
        (['clang', '-O3', '-march=x86-64-v3', '-pthread', src / 'c_1brc.c', '-lm', '-o', exe['C']], ROOT),
        (['clang', '-O3', '-pthread', src / 'gen_1brc.c', '-lm', '-o', BUILD / 'gen'], ROOT),
        (['rustc', '-C', 'opt-level=3', '-C', 'lto=thin', '-C', 'codegen-units=1', '-C', 'target-cpu=x86-64-v3',
          '-C', 'panic=abort', src / 'rust_1brc.rs', '-o', exe['Rust']], ROOT),
        (['blood', 'build', '--release', '-o', exe['Blood'], 'brc.main'], pkg),
    ):
        subprocess.run(cmd, check=True, cwd=cwd, capture_output=True)
    return exe


def once(cmd: list, out: Path) -> tuple[float, float]:
    def cpu() -> float:
        u = resource.getrusage(resource.RUSAGE_CHILDREN)
        return u.ru_utime + u.ru_stime
    c, t = cpu(), time.perf_counter()
    with out.open('wb') as f:
        subprocess.run(cmd, check=True, stdout=f)
    return (time.perf_counter() - t) * 1000, (cpu() - c) * 1000


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--blood', type=Path, required=True, help='checkout of github.com/anomalyco/blood')
    ap.add_argument('--rows', type=int, default=100_000_000)
    ap.add_argument('--runs', type=int, default=5)
    ap.add_argument('--data', type=Path, help='use this file and do not make one')
    ap.add_argument('--json', type=Path)
    a = ap.parse_args()
    exe = build(a.blood / 'bench/1brc')
    data = a.data or BUILD / f'{a.rows}.txt'
    if not data.exists():
        subprocess.run([BUILD / 'gen', str(a.rows), data], check=True, stdout=subprocess.DEVNULL)
    result = {}
    with tempfile.TemporaryDirectory() as tmp:
        for mode, pre in (('all processors', []), ('one processor', ['taskset', '-c', '1'])):
            times = {k: [] for k in exe}
            for i in range(a.runs + 1):
                for k, x in exe.items():
                    t = once([*pre, x, data], Path(tmp) / k)
                    if i:
                        times[k].append(t)
                if len({(Path(tmp) / k).read_bytes() for k in exe}) != 1:
                    sys.exit('the outputs differ')
            result[mode] = {k: {'elapsed_ms': round(statistics.median(x[0] for x in v), 1),
                                'cpu_ms': round(statistics.median(x[1] for x in v), 1)} for k, v in times.items()}
            print(f'{mode}, {a.rows} rows, {a.runs} runs, median')
            for k, v in result[mode].items():
                print(f'  {k:6} {v["elapsed_ms"]:8.1f} ms elapsed  {v["cpu_ms"]:8.1f} ms processor time')
    if a.json:
        a.json.write_text(json.dumps({'rows': a.rows, 'runs': a.runs, 'processors': os.cpu_count(), 'times': result}, indent=1) + '\n')


if __name__ == '__main__':
    main()
