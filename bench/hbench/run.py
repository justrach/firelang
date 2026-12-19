#!/usr/bin/env python3
"""Build and time Fire vs clang -O3 on the five hbench kernels.

Cold-process wall time, 1 warmup + 2 timed passes (median). Exact RESULT=
parity is required; a mismatch exits nonzero.
"""
from __future__ import annotations

import argparse
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / '.fire-build' / 'hbench'
BENCHES = (
    '01_sieve',
    '02_nbody',
    '03_matmul',
    '04_mandelbrot',
    '05_quicksort',
)


def run(cmd, timeout=180):
    t0 = time.perf_counter()
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    ms = (time.perf_counter() - t0) * 1000
    return p.stdout.strip(), ms, p.returncode, p.stderr


def build_c(name: str) -> Path:
    src = ROOT / 'bench' / 'hbench' / 'c' / f'{name}.c'
    exe = OUT / f'{name}_c'
    r = subprocess.run(
        ['clang', '-O3', '-o', str(exe), str(src), '-lm'],
        capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f'clang {name} failed:\n{r.stderr}')
    return exe


def build_fire(name: str) -> Path:
    src = ROOT / 'bench' / 'hbench' / f'{name}.fire'
    exe = OUT / name
    r = subprocess.run(
        [str(ROOT / 'fire'), 'build', '--release', str(src), '-o', str(exe)],
        capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f'fire {name} failed:\n{r.stderr}\n{r.stdout}')
    return exe


def time_exe(path: Path, warmup: int, timed: int):
    out = None
    for _ in range(warmup):
        out, _, rc, err = run([str(path)])
        if rc != 0:
            raise SystemExit(f'{path} warmup rc={rc} stderr={err!r} stdout={out!r}')
    samples = []
    for _ in range(timed):
        out, ms, rc, err = run([str(path)])
        if rc != 0:
            raise SystemExit(f'{path} timed rc={rc} stderr={err!r} stdout={out!r}')
        samples.append(ms)
    return out, statistics.median(samples)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--warmup', type=int, default=1)
    ap.add_argument('--timed', type=int, default=2)
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    print(f'hbench  Fire vs clang -O3  warmup={args.warmup} timed={args.timed} (median ms)')
    print()
    print('| Benchmark | Fire RESULT | C RESULT | Fire ms | C ms | vs C |')
    print('|---|---|---:|---:|---:|---:|')
    failed = False
    for name in BENCHES:
        fire = build_fire(name)
        c = build_c(name)
        fo, fm = time_exe(fire, args.warmup, args.timed)
        co, cm = time_exe(c, args.warmup, args.timed)
        ok = fo == co and fo.startswith('RESULT=')
        if not ok:
            failed = True
        ratio = fm / cm if cm > 0 else float('inf')
        mark = 'OK' if ok else 'MISMATCH'
        print(f'| `{name}` {mark} | `{fo}` | `{co}` | {fm:.1f} | {cm:.1f} | {ratio:.2f}x |')
    if failed:
        sys.exit(1)


if __name__ == '__main__':
    main()
