#!/usr/bin/env python3
"""Build and time Fire vs the host C compiler on the five hbench kernels.

Cold-process wall time, 1 warmup + 2 timed passes (median). Exact RESULT=
parity is required; a mismatch exits nonzero.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / '.fire-build' / 'hbench'
BENCHES = (
    ('01_sieve', ['-O3']),
    ('02_nbody', ['-O3', '-lm']),
    ('03_matmul', ['-O3']),
    ('04_mandelbrot', ['-O3']),
    ('05_quicksort', ['-O3']),
)

# Fire 0.0.3.6 numbers from the H chart (Linux x86_64, Ryzen 9 7950X).
BASELINE_FIRE_MS = {
    '01_sieve': 1461.67,
    '02_nbody': 21642.31,
    '03_matmul': 2470.94,
    '04_mandelbrot': 3558.92,
    '05_quicksort': 2555.45,
}
BASELINE_C_MS = {
    '01_sieve': 82.36,
    '02_nbody': 762.97,
    '03_matmul': 17.29,
    '04_mandelbrot': 765.63,
    '05_quicksort': 88.09,
}


def fire_bin() -> Path:
    for name in ('fire', 'firec'):
        p = ROOT / name
        if p.exists():
            return p
    raise SystemExit('no ./fire or ./firec in the checkout root')


def cc_bin() -> str:
    if platform.system() == 'Darwin':
        return os.environ.get('CC', 'clang')
    return os.environ.get('CC', 'cc')


def c_src(name: str) -> Path:
    nested = HERE / 'c' / f'{name}.c'
    if nested.exists():
        return nested
    top = HERE / f'{name}.c'
    if top.exists():
        return top
    raise SystemExit(f'missing C source for {name}')


def run(cmd, timeout=180):
    t0 = time.perf_counter()
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    ms = (time.perf_counter() - t0) * 1000
    return p.stdout, p.stderr, ms, p.returncode


def result_line(stdout: str, name: str) -> str:
    for raw in stdout.splitlines():
        if raw.startswith('RESULT='):
            return raw.strip()
    raise SystemExit(f'{name}: missing RESULT= in stdout:\n{stdout}')


def compile_c(name: str, extra: list[str], cc: str) -> Path:
    src = c_src(name)
    out = BUILD / f'{name}_c'
    cmd = [cc, '-std=c11', *extra, str(src), '-o', str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f'{cc} {name} failed:\n{r.stderr}\n{r.stdout}')
    return out


def compile_fire(name: str, firec: Path) -> Path:
    src = HERE / f'{name}.fire'
    out = BUILD / f'{name}_fire'
    r = subprocess.run(
        [str(firec), 'build', '--release', str(src), '-o', str(out)],
        capture_output=True, text=True, cwd=ROOT)
    if r.returncode != 0:
        raise SystemExit(f'fire {name} failed:\n{r.stderr}\n{r.stdout}')
    return out


def one_shot(exe: Path) -> tuple[float, str]:
    stdout, stderr, ms, rc = run([str(exe)])
    if rc != 0:
        raise SystemExit(f'{exe} rc={rc} stderr={stderr!r} stdout={stdout!r}')
    return ms, result_line(stdout, exe.name)


def measure(exe: Path, warmups: int, timed: int) -> tuple[float, str, list[float]]:
    result = None
    samples = []
    for i in range(warmups + timed):
        ms, line = one_shot(exe)
        if result is None:
            result = line
        elif line != result:
            raise SystemExit(f'{exe.name}: RESULT changed {result!r} -> {line!r}')
        if i >= warmups:
            samples.append(ms)
    return statistics.median(samples), result, samples


def cpu_label() -> str:
    if platform.system() == 'Linux':
        try:
            for line in Path('/proc/cpuinfo').read_text().splitlines():
                if line.startswith('model name'):
                    return line.split(':', 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or platform.machine()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--warmup', '--warmups', dest='warmups', type=int, default=1)
    parser.add_argument('--timed', type=int, default=2)
    parser.add_argument('--json', type=Path)
    parser.add_argument('--only', action='append')
    parser.add_argument('--skip-fire', action='store_true')
    args = parser.parse_args()
    if args.warmups < 0 or args.timed < 1:
        parser.error('need timed >= 1 and warmups >= 0')

    BUILD.mkdir(parents=True, exist_ok=True)
    names = [b[0] for b in BENCHES]
    if args.only:
        want = set(args.only)
        unknown = want - set(names)
        if unknown:
            parser.error(f'unknown benches: {sorted(unknown)}')
        benches = [b for b in BENCHES if b[0] in want]
    else:
        benches = list(BENCHES)

    cc = cc_bin()
    firec = None if args.skip_fire else fire_bin()
    rows = []
    print(f'host: {platform.system()} {platform.machine()}  cpu: {cpu_label()}')
    print(f'cc: {cc}  protocol: {args.warmups} warmup + {args.timed} timed cold processes')
    print()
    print('| Benchmark | Fire RESULT | C RESULT | Fire ms | C ms | vs C |')
    print('|---|---|---:|---:|---:|---:|')

    failed = False
    for name, extra in benches:
        c_exe = compile_c(name, extra, cc)
        c_ms, c_res, c_samples = measure(c_exe, args.warmups, args.timed)
        if args.skip_fire:
            fire_ms, fire_res, fire_samples = float('nan'), c_res, []
            ratio = float('nan')
            vs_old = float('nan')
            ok = True
        else:
            fire_exe = compile_fire(name, firec)
            fire_ms, fire_res, fire_samples = measure(fire_exe, args.warmups, args.timed)
            ok = fire_res == c_res
            if not ok:
                failed = True
            ratio = fire_ms / c_ms if c_ms else float('inf')
            vs_old = fire_ms / BASELINE_FIRE_MS[name]
        mark = 'OK' if ok else 'MISMATCH'
        print(
            f'| `{name}` {mark} | `{fire_res}` | `{c_res}` | '
            f'{fire_ms:.1f} | {c_ms:.1f} | {ratio:.2f}x |'
        )
        rows.append(
            {
                'bench': name,
                'c_ms': c_ms,
                'c_samples_ms': c_samples,
                'fire_ms': fire_ms,
                'fire_samples_ms': fire_samples,
                'ratio_vs_c': ratio,
                'ratio_vs_fire_0_0_3_6': vs_old,
                'baseline_fire_0_0_3_6_ms': BASELINE_FIRE_MS[name],
                'baseline_c_chart_ms': BASELINE_C_MS[name],
                'result': c_res,
                'fire_result': fire_res,
                'ok': ok,
            }
        )

    report = {
        'protocol': {
            'warmups': args.warmups,
            'timed': args.timed,
            'kind': 'cold-process wall time',
        },
        'host': {
            'system': platform.system(),
            'machine': platform.machine(),
            'cpu': cpu_label(),
            'cc': cc,
        },
        'benchmarks': rows,
    }
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + '\n')
        print(args.json)
    if failed:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
