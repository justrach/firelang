#!/usr/bin/env python3
"""Grade submissions: build, compare with the reference on fresh hidden cases, and time.

A submission folder holds LANG/TASK.EXT. Every case comes from the task's gen.py and a seed
that is chosen at grading time, and the expected bytes come from the task's ref.py.
Output has to match byte for byte. There is no normalization.
"""
from __future__ import annotations

import argparse
import json
import os
import resource
import secrets
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import toolchains as tc

HERE = Path(__file__).resolve().parent
TASKS = HERE / 'tasks'
CASE_TIMEOUT = 10.0
PERF_TIMEOUT = 60.0


def task_ids(only: list[str] | None = None) -> list[str]:
    ids = sorted(p.parent.name for p in TASKS.glob('*/spec.md'))
    if only:
        missing = set(only) - set(ids)
        if missing:
            raise SystemExit(f'unknown tasks: {sorted(missing)}')
        ids = [i for i in ids if i in only]
    return ids


def python(script: Path, *args: str, stdin: bytes = b'', timeout: float = 900) -> bytes:
    r = subprocess.run([sys.executable, '-I', str(script), *args], input=stdin,
                       capture_output=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f'{script} failed:\n{r.stderr.decode(errors="replace")}')
    return r.stdout


def cases(task: str, seed: int, perf: bool, cache: Path) -> dict:
    """{'cases': [[name, input, expected]], 'perf': [input, expected]} for one seed."""
    folder = cache / f'{task}-{seed}'
    folder.mkdir(parents=True, exist_ok=True)
    gen, ref = TASKS / task / 'gen.py', TASKS / task / 'ref.py'
    listing = json.loads(python(gen, 'hidden', str(seed)))
    out = {'cases': []}
    for name, text in listing:
        data = text.encode('latin-1')
        out['cases'].append((name, data, python(ref, stdin=data)))
    if perf:
        inp, exp = folder / 'perf.in', folder / 'perf.out'
        if not exp.exists():
            inp.write_bytes(python(gen, 'perf', str(seed)))
            exp.write_bytes(python(ref, stdin=inp.read_bytes()))
        out['perf'] = (inp.read_bytes(), exp.read_bytes())
    return out


def limits() -> None:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 26, 1 << 26))


def run(exe: Path, data: bytes, timeout: float) -> tuple[str, float, bytes]:
    t0 = time.perf_counter()
    try:
        r = subprocess.run([str(exe)], input=data, capture_output=True, timeout=timeout, preexec_fn=limits)
    except subprocess.TimeoutExpired:
        return 'timeout', timeout, b''
    ms = (time.perf_counter() - t0) * 1000
    return ('ok' if r.returncode == 0 else f'exit {r.returncode}'), ms, r.stdout


def grade(lang: str, task: str, src: Path, tests: dict, bins: Path) -> dict:
    exe = bins / f'{task}-{lang}'
    exe.unlink(missing_ok=True)
    accepted, diagnostics = tc.build(lang, src, exe)
    row = {'task': task, 'lang': lang, 'accepted': accepted, 'failed_cases': [],
           'source_bytes': src.stat().st_size}
    if not accepted:
        row.update(verdict='rejected', diagnostics=diagnostics[-1500:])
        return row
    row['binary_bytes'] = exe.stat().st_size
    for name, data, want in tests['cases']:
        status, _, got = run(exe, data, CASE_TIMEOUT)
        if status != 'ok' or got != want:
            row['failed_cases'].append([name, status if status != 'ok' else 'wrong output'])
    row['cases'] = len(tests['cases'])
    row['verdict'] = 'correct' if not row['failed_cases'] else 'wrong'
    return row


def time_perf(rows: list[dict], tests: dict, bins: Path, runs: int) -> None:
    """Interleaves the languages, so that machine noise falls on all of them alike."""
    for task in sorted({r['task'] for r in rows}):
        group = [r for r in rows if r['task'] == task and r['verdict'] == 'correct']
        data, want = tests[task]['perf']
        samples: dict[int, list[float]] = {id(r): [] for r in group}
        for i in range(runs + 1):
            for r in group:
                if r.get('perf') in ('timeout', 'wrong output') or str(r.get('perf', '')).startswith('exit'):
                    continue
                status, ms, got = run(bins / f"{task}-{r['lang']}", data, PERF_TIMEOUT)
                if status != 'ok' or got != want:
                    r['perf'] = status if status != 'ok' else 'wrong output'
                    r['verdict'] = 'wrong' if r['perf'] != 'timeout' else 'slow'
                elif i:
                    samples[id(r)].append(ms)
        for r in group:
            if samples[id(r)] and 'perf' not in r:
                r['perf'] = 'ok'
                r['perf_ms'] = round(statistics.median(samples[id(r)]), 2)
                r['perf_samples'] = [round(x, 2) for x in samples[id(r)]]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('submissions', type=Path)
    ap.add_argument('--langs', help='comma-separated; default: every language with a folder in submissions')
    ap.add_argument('--task', action='append')
    ap.add_argument('--seed', type=int, default=None, help='default: a fresh random seed')
    ap.add_argument('--no-perf', action='store_true')
    ap.add_argument('--runs', type=int, default=5)
    ap.add_argument('--jobs', type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument('--json', type=Path)
    args = ap.parse_args()
    seed = args.seed if args.seed is not None else secrets.randbelow(1 << 31)
    langs = args.langs.split(',') if args.langs else [x for x in tc.LANGS if (args.submissions / x).is_dir()]
    build = tc.ROOT / '.fire-build' / 'crucible'
    bins = build / 'bin' / args.submissions.resolve().name
    bins.mkdir(parents=True, exist_ok=True)
    ids = task_ids(args.task)

    with ThreadPoolExecutor(args.jobs) as pool:
        tests = dict(zip(ids, pool.map(lambda t: cases(t, seed, not args.no_perf, build / 'cases'), ids)))

        def one(job):
            lang, task = job
            src = args.submissions / lang / f'{task}.{tc.EXT[lang]}'
            if not src.exists():
                return {'task': task, 'lang': lang, 'verdict': 'missing', 'accepted': False, 'failed_cases': []}
            return grade(lang, task, src, tests[task], bins)

        rows = list(pool.map(one, [(l, t) for t in ids for l in langs]))
    if not args.no_perf:
        time_perf(rows, tests, bins, args.runs)

    report = {'seed': seed, 'tasks': ids, 'versions': {l: tc.version(l) for l in langs if tc.available(l)}, 'rows': rows}
    if args.json:
        args.json.write_text(json.dumps(report, indent=1) + '\n')
    width = max(map(len, ids), default=4)
    print(f'seed {seed}')
    print('task'.ljust(width), *[l.rjust(18) for l in langs])
    for t in ids:
        cells = []
        for l in langs:
            r = next(r for r in rows if r['task'] == t and r['lang'] == l)
            cells.append((f"{r['perf_ms']:.1f} ms" if r['verdict'] == 'correct' and 'perf_ms' in r else r['verdict']).rjust(18))
        print(t.ljust(width), *cells)
    for l in langs:
        mine = [r for r in rows if r['lang'] == l]
        print(l, {v: sum(r['verdict'] == v for r in mine) for v in ('correct', 'wrong', 'slow', 'rejected', 'missing')})
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
