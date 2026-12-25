#!/usr/bin/env python3
"""Build and time the hbench kernels: Fire against C and, with --upstream, Rust, Zig and Go.
With --langs also Blood (https://github.com/anomalyco/blood): blood/ has our ports, hbench has none.

Each run is a new process: 1 warmup and 5 timed runs, median. All languages take turns, so that
noise falls on all of them alike. Every run has to print the same RESULT= line, or nothing is reported.
The JSON report also has the peak memory of one more run (Linux, with GNU time).

--upstream DIR is a checkout of https://github.com/hlangdev/hbench. Its Rust, Zig and Go programs are
built with the flags that its scripts/run.py uses. The C programs in c/ are copies of the ones there.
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
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / '.fire-build' / 'hbench'
BENCHES = {
    '01_sieve': 'odd-only bit sieve, 100M',
    '02_nbody': '5-body f64, 20M steps',
    '03_matmul': '512x512 f64, i-k-j',
    '04_mandelbrot': '2048x2048, 256 iterations',
    '05_quicksort': 'Hoare u64, 2M elements',
    '06_sha256': 'SHA-256 of 128 MiB',
    '07_hashmap': 'open addressing, insert, find, delete',
    '08_binary_trees': 'allocate and free trees of depth 4 to 16',
    '09_json_parse': 'recursive-descent parser',
    '10_dijkstra': 'binary heap, 200k nodes',
    '11_fft': 'radix-2, 262144 points, 12 passes',
    '12_raytrace': '512x512, spheres and a plane',
    '13_lz77': 'compress and expand 16 MiB',
    '14_blake3': 'BLAKE3 of 128 MiB',
    '15_regex_nfa': '29-state Thompson NFA, 400k lines',
    '16_mt_mandelbrot': 'threads, 4096x4096',
    '17_mt_matmul': 'threads, 1024x1024 f64',
    '18_mt_raytrace': 'threads, 1024x1024, 16 rays per pixel',
    '19_mt_blake3': 'threads, 256 MiB',
    '20_mt_binary_trees': 'threads, trees of depth 4 to 16',
}
LANGS = {'fire': 'Fire', 'c': 'C', 'rs': 'Rust', 'zig': 'Zig', 'go': 'Go', 'blood': 'Blood'}
TIMEOUT_S = 180.0   # a program that hangs must not hang the host


def c_command(src: Path, out: Path) -> list[str]:
    if os.name == 'nt':
        zig = shutil.which('zig')
        if not zig:
            raise SystemExit('no C compiler: put zig on PATH')
        return [zig, 'cc', '-O3', '-ffp-contract=off', str(src), '-lm', '-o', str(out)]
    cc = os.environ.get('CC') or shutil.which('clang' if platform.system() == 'Darwin' else 'gcc') or 'cc'
    return [cc, '-std=c11', '-O3', '-ffp-contract=off', '-pthread', str(src), '-lm', '-o', str(out)]


def command(lang: str, name: str, out: Path, upstream: Path | None, cache: str) -> list[str]:
    if lang == 'fire':
        cli = ROOT / ('firec.cmd' if os.name == 'nt' else 'firec')
        return [str(cli), 'build', '--release', str(HERE / f'{name}.fire'), '-o', str(out)]
    if lang == 'c':
        return c_command(HERE / 'c' / f'{name}.c', out)
    if lang == 'blood':
        # Blood builds packages: this one is the single namespace `app`.
        shutil.copyfile(HERE / 'blood' / f'{name}.blood', Path(cache) / 'main.blood')
        (Path(cache) / 'package.blood').write_text('Package {\n    name: "app"\n    entry: "app.main"\n}\n')
        return ['blood', 'build', '--release', '-o', str(out)]
    src = str(upstream / 'benchmarks' / name / f'bench.{lang}')
    return {
        'rs': ['rustc', '-C', 'opt-level=3', src, '-o', str(out)],
        'zig': ['zig', 'build-exe', '-O', 'ReleaseFast', '--cache-dir', cache, '--global-cache-dir', cache, src, f'-femit-bin={out}'],
        'go': ['go', 'build', '-o', str(out), src],
    }[lang]


def build(lang: str, name: str, upstream: Path | None, cache: str) -> Path:
    out = BUILD / f'{name}_{lang}{".exe" if os.name == "nt" else ""}'
    out.unlink(missing_ok=True)
    r = subprocess.run(command(lang, name, out, upstream, cache), cwd=cache if lang == 'blood' else ROOT, capture_output=True, text=True)
    if r.returncode or not out.exists():
        raise SystemExit(f'{name}: {LANGS[lang]} build failed:\n{r.stderr}\n{r.stdout}')
    return out


def cpu_ms() -> float:
    """User and system time of the children so far."""
    t = os.times()
    return (t.children_user + t.children_system) * 1000


def once(exe: Path, timeout: float, expected: bytes | None = None) -> tuple[float, float, str]:
    c0, t0 = cpu_ms(), time.perf_counter()
    try:
        p = subprocess.run([str(exe)], capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise SystemExit(f'{exe.name}: stopped after {timeout:.0f} s')
    wall, cpu = (time.perf_counter() - t0) * 1000, cpu_ms() - c0
    if expected is not None and p.stdout != expected:
        raise SystemExit(f'{exe.name}: changed output {p.stdout[:200]!r}, expected {expected!r}')
    line = next((x.strip() for x in p.stdout.decode().splitlines() if x.startswith('RESULT=')), '')
    if p.returncode or not line:
        raise SystemExit(f'{exe.name}: exit status {p.returncode}, no RESULT= line\n{p.stderr}\n{p.stdout[:500]}')
    return wall, cpu, line


def peak_kb(exe: Path, timeout: float, expected: bytes | None = None) -> int | None:
    """Peak memory of one more run, with GNU time. A child of Python itself starts with Python's peak."""
    gnu = '/usr/bin/time'
    if platform.system() != 'Linux' or not Path(gnu).exists():
        return None
    p = subprocess.run([gnu, '-f', '%M', str(exe)], capture_output=True, timeout=timeout)
    if expected is not None and (p.returncode or p.stdout != expected):
        raise SystemExit(f'{exe.name}: peak memory run failed or output changed')
    return int(p.stderr.split()[-1])


def cpu_label() -> str:
    try:
        for line in Path('/proc/cpuinfo').read_text().splitlines():
            if line.startswith('model name'):
                return line.split(':', 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--upstream', type=Path, help='hbench checkout, for Rust, Zig and Go')
    ap.add_argument('--langs', help='comma-separated, default: fire,c and with --upstream also rs,zig,go')
    ap.add_argument('--only', action='append', metavar='KERNEL')
    ap.add_argument('--warmup', type=int, default=1)
    ap.add_argument('--timed', type=int, default=5)
    ap.add_argument('--timeout', type=float, default=TIMEOUT_S, help='seconds per run')
    ap.add_argument('--json', type=Path)
    ap.add_argument('--baseline-tree', type=Path, help='compare two seeded Fire checkouts on unchanged kernels')
    ap.add_argument('--check-only', action='store_true', help='with --baseline-tree, check proofs and results without timing')
    a = ap.parse_args()
    if a.warmup < 0 or a.timed < 1:
        ap.error('need --timed 1 or more and --warmup 0 or more')
    langs = a.langs.split(',') if a.langs else ['fire', 'c'] + (['rs', 'zig', 'go'] if a.upstream else [])
    if set(langs) - set(LANGS) or set(a.only or []) - set(BENCHES):
        ap.error(f'languages: {",".join(LANGS)}; kernels: {" ".join(BENCHES)}')
    if set(langs) - {'fire', 'c', 'blood'} and not a.upstream:
        ap.error('Rust, Zig and Go need --upstream')
    names, labels, metadata = a.only or BENCHES, dict(LANGS), {}
    if a.baseline_tree:
        if platform.system() not in ('Darwin', 'Linux') or a.langs or a.upstream or not a.json:
            ap.error('--baseline-tree requires a native macOS or Linux host and --json, without --langs or --upstream')
        if (a.warmup, a.timed) != (1, 5):
            ap.error('paired compiler runs require one warmup and five timed processes')
        import compiler_pair as pair
        a.baseline_tree = a.baseline_tree.resolve()
        names = pair.common(ROOT, a.baseline_tree, names, bool(a.only))
        labels['baseline'] = 'Baseline Fire'
        langs = ['fire', 'baseline', 'c']
    elif a.check_only:
        ap.error('--check-only requires --baseline-tree')
    else:
        BUILD.mkdir(parents=True, exist_ok=True)

    if not a.check_only:
        print(f'{platform.system()} {platform.machine()}, {cpu_label()}, {os.cpu_count()} CPUs. '
              f'{a.warmup} warmup and {a.timed} timed runs, median wall time in ms; CPU time in brackets for the threaded kernels.\n')
        other = 'baseline' if a.baseline_tree else 'fastest'
        print('| kernel |', ' | '.join(labels[x] for x in langs), f'| Fire / C | Fire / {other} |\n|---|' + '---:|' * (len(langs) + 2))
    report = []
    with tempfile.TemporaryDirectory(prefix='hbench-') as cache:
        if a.baseline_tree:
            drivers, metadata['paired_sha256'] = pair.stage(ROOT, a.baseline_tree, Path(cache))
            # Check the entire requested set before measuring even the first kernel.
            checked = {name: pair.prepare(HERE, Path(cache), drivers, name, c_command, a.timeout)
                       for name in names}
        for name in names:
            expected, trust = None, {}
            if a.baseline_tree:
                exes, expected, trust = checked[name]
                if a.check_only:
                    print(f'{name}: both checked builds match C')
                    report.append({'kernel': name, 'result': expected.decode().rstrip('\n'), 'trust': trust})
                    continue
            else:
                exes = {x: build(x, name, a.upstream, cache) for x in langs}
            wall, cpu, results = {x: [] for x in langs}, {x: [] for x in langs}, {}
            for i in range(a.warmup + a.timed):
                for x in langs:
                    w, c, line = once(exes[x], a.timeout, expected)
                    if results.setdefault(x, line) != line:
                        raise SystemExit(f'{name}: {labels[x]} printed {results[x]} and then {line}')
                    if i >= a.warmup:
                        wall[x].append(w)
                        cpu[x].append(c)
            if len(set(results.values())) != 1:
                raise SystemExit(f'{name}: different results: {results}')
            w = {x: statistics.median(v) for x, v in wall.items()}
            c = {x: statistics.median(v) for x, v in cpu.items()}
            threads = '_mt_' in name
            cells = [f'{w[x]:.0f}' + (f' ({c[x]:.0f})' if threads else '') for x in langs]
            rest = [w['baseline']] if a.baseline_tree else [w[x] for x in langs if x != 'fire']
            cells += [f"{w['fire'] / w['c']:.2f}×" if {'fire', 'c'} <= set(langs) else '',
                      f"{w['fire'] / min(rest):.2f}×" if 'fire' in langs and rest else '']
            print(f'| `{name}` |', ' | '.join(cells), '|', flush=True)
            report.append({'kernel': name, 'result': results[langs[0]], 'wall_ms': wall, 'cpu_ms': cpu,
                           'peak_kb': {x: peak_kb(exes[x], a.timeout, expected) for x in langs}})
            if trust:
                report[-1]['trust'] = trust
    if a.json:
        host = {'system': platform.system(), 'machine': platform.machine(), 'cpu': cpu_label(), 'cpus': os.cpu_count()}
        data = {'host': host, 'warmup': 0 if a.check_only else a.warmup, 'timed': 0 if a.check_only else a.timed,
                'kernels': report, **metadata}
        a.json.write_text(json.dumps(data, indent=1) + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
