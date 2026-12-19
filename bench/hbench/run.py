#!/usr/bin/env python3
"""Build and time Fire vs the host C compiler on the five hbench kernels.

Cold-process wall time, 1 warmup + 2 timed passes (median). Exact RESULT=
parity is required; a mismatch exits nonzero.

Every process has a per-run timeout so a bad Fire binary cannot hang the host.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / '.fire-build' / 'hbench'
BENCHES = (
    ('01_sieve', 'odd-only bit sieve, 100M'),
    ('02_nbody', '5-body f64, 20M steps'),
    ('03_matmul', '512x512 f64, i-k-j'),
    ('04_mandelbrot', '2048x2048, 256 iter'),
    ('05_quicksort', 'Hoare u64, 2M elems'),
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

# Generous per-process cap. A hung Hoare split must not pin the VM.
DEFAULT_TIMEOUT_S = {
    '01_sieve': 60,
    '02_nbody': 180,
    '03_matmul': 120,
    '04_mandelbrot': 180,
    '05_quicksort': 90,
}


def fire_cmd() -> list[str]:
    if os.name == 'nt':
        return [str(ROOT / 'firec.cmd')]
    cli = ROOT / 'firec'
    if cli.is_file():
        return [str(cli)]
    fire = ROOT / 'fire'
    if fire.is_file():
        return [str(fire)]
    raise SystemExit('no ./fire, ./firec, or ./firec.cmd in the checkout root')


def which_zig() -> str | None:
    zig = shutil.which('zig')
    if zig:
        return zig
    for cand in (
        Path(r'C:\Users\Docker\tools\zig-x86_64-windows-0.17.1\zig.exe'),
        Path(r'C:\Users\Docker\tools\fire-tools\ziglang\zig.exe'),
    ):
        if cand.is_file():
            return str(cand)
    return None


def exe_name(stem: str) -> str:
    return stem + ('.exe' if os.name == 'nt' else '')


def c_src(name: str) -> Path:
    nested = HERE / 'c' / f'{name}.c'
    if nested.exists():
        return nested
    top = HERE / f'{name}.c'
    if top.exists():
        return top
    raise SystemExit(f'missing C source for {name}')


def compile_c(name: str, out: Path) -> None:
    src = c_src(name)
    zig = which_zig() if os.name == 'nt' else None
    if zig:
        cmd = [zig, 'cc', '-O3', '-ffp-contract=off', str(src), '-o', str(out)]
        if name.startswith('02_'):
            cmd.insert(-2, '-lm')
    else:
        if platform.system() == 'Darwin':
            cc = os.environ.get('CC') or shutil.which('clang') or 'clang'
        else:
            cc = os.environ.get('CC') or shutil.which('clang') or shutil.which('gcc') or shutil.which('cc')
        if not cc:
            raise SystemExit('no C compiler (zig cc / clang / gcc)')
        cmd = [cc, '-std=c11', '-O3', str(src), '-o', str(out)]
        if name.startswith('02_'):
            cmd.append('-lm')
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f'C build failed {src.name}:\n{r.stderr}\n{r.stdout}')


def compile_fire(name: str, out: Path) -> None:
    src = HERE / f'{name}.fire'
    cmd = fire_cmd() + ['build', '--release', str(src), '-o', str(out)]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f'Fire build failed {src.name}:\n{r.stderr}\n{r.stdout}')


def one_shot(exe: Path, timeout_s: float) -> tuple[float, str]:
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [str(exe)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as exc:
        raise SystemExit(
            f'{exe.name}: timed out after {timeout_s:.0f}s (hung or too slow)'
        ) from exc
    ms = (time.perf_counter() - t0) * 1000.0
    if proc.returncode != 0:
        raise SystemExit(
            f'{exe.name} exited {proc.returncode}:\n{proc.stderr}\n{proc.stdout}'
        )
    line = ''
    for raw in proc.stdout.splitlines():
        if raw.startswith('RESULT='):
            line = raw.strip()
            break
    if not line:
        raise SystemExit(f'{exe.name}: missing RESULT= in stdout:\n{proc.stdout!r}')
    return ms, line


def measure(exe: Path, timeout_s: float, warmups: int, timed: int) -> tuple[float, str, list[float]]:
    result = None
    samples: list[float] = []
    for i in range(warmups + timed):
        ms, line = one_shot(exe, timeout_s)
        if result is None:
            result = line
        elif line != result:
            raise SystemExit(f'{exe.name}: RESULT changed {result!r} -> {line!r}')
        if i >= warmups:
            samples.append(ms)
    return statistics.median(samples), result, samples  # type: ignore[arg-type]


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
    parser.add_argument('--timeout', type=float, default=0, help='override per-run timeout seconds')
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

    print(f'host: {platform.system()} {platform.machine()}  cpu: {cpu_label()}')
    print(f'protocol: {args.warmups} warmup + {args.timed} timed cold processes (timeout per run)')
    print()
    print('| Benchmark | Fire RESULT | C RESULT | Fire ms | C ms | vs C |')
    print('|---|---|---:|---:|---:|---:|')

    rows = []
    for name, _desc in benches:
        timeout_s = args.timeout if args.timeout > 0 else DEFAULT_TIMEOUT_S[name]
        c_exe = BUILD / exe_name(f'{name}_c')
        compile_c(name, c_exe)
        c_ms, c_res, c_samples = measure(c_exe, timeout_s, args.warmups, args.timed)
        if args.skip_fire:
            fire_ms, fire_res, fire_samples = float('nan'), c_res, []
            ratio = float('nan')
            vs_old = float('nan')
            ok = True
        else:
            f_exe = BUILD / exe_name(f'{name}_fire')
            compile_fire(name, f_exe)
            fire_ms, fire_res, fire_samples = measure(f_exe, timeout_s, args.warmups, args.timed)
            if fire_res != c_res:
                raise SystemExit(
                    f'{name}: RESULT mismatch\n  C:    {c_res}\n  Fire: {fire_res}'
                )
            ratio = fire_ms / c_ms if c_ms else float('inf')
            vs_old = fire_ms / BASELINE_FIRE_MS[name]
            ok = True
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
            'timeout_s': args.timeout or DEFAULT_TIMEOUT_S,
        },
        'host': {
            'system': platform.system(),
            'machine': platform.machine(),
            'cpu': cpu_label(),
        },
        'benchmarks': rows,
    }
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + '\n')
        print(args.json)
    return 0


if __name__ == '__main__':
    sys.exit(main())
