#!/usr/bin/env python3
"""Development search for faster Fire self-compilation on macOS or Linux.

Build temporary compilers from the installed .fire-build/firec. Time each on
the *original* stripped bootstrap with --system, including startup and object
output, excluding linking and validation. This is neither a full bootstrap
time nor evidence of speedups for checked builds. Never install a candidate.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
INSTALLED = ROOT / '.fire-build/firec'
DEFAULT = (32, 340)
CHECKED = ('ring', 'maximum_byte', 'factorial')


def variant(source, limit, budget):
    if (limit, budget) == DEFAULT:
        return source
    # This policy compiler only compiles other compilers. Use it to build
    # the original, unmodified Fire compiler for timing. No guard or extra
    # branch in hot code. No changed policy in the measured executable.
    prefix = b'def foldHelper(e,d):bool:='
    line, = (s for s in source.splitlines() if s.startswith(prefix))
    new = line
    if limit != 32:
        old = b'let n:=fD(e6(d),32,d);let r:=32-n'
        if new.count(old) != 1:
            raise ValueError('unexpected helper size calculation')
        new = new.replace(old, old.replace(b'32', str(limit).encode()))
    if budget != 340:
        old = b'ce(299)+r>340'
        if new.count(old) != 1:
            raise ValueError('unexpected caller budget')
        new = new.replace(old, f'ce(299)+r>{budget}'.encode())
    return source.replace(line, new, 1)


def emit(compiler, source, output, system=True):
    command = [compiler] + (['--system'] if system else [])
    with source.open('rb') as inp, output.open('wb') as out:
        start = time.perf_counter_ns()
        subprocess.run(command, stdin=inp, stdout=out, check=True, timeout=60)
        elapsed = time.perf_counter_ns() - start
    data = output.read_bytes()
    if not data:
        raise ValueError(f'{compiler} produced no object for {source}')
    return data, elapsed


def equal(actual, expected, what):
    if actual != expected:
        raise ValueError(f'object mismatch for {what}')


def build(folder, original, config, checked, expected):
    folder.mkdir()
    source = folder / 'compiler.fire'
    source.write_bytes(variant(original.read_bytes(), *config))
    if source.stat().st_size >= 512 * 1024:
        raise ValueError('variant exceeds bootstrap size budget')
    previous = INSTALLED
    for stage in (1, 2):
        obj = folder / f'stage{stage}.o'
        stage_bytes, _ = emit(previous, source, obj)
        compiler = folder / f'stage{stage}'
        subprocess.run(['/bin/sh', ROOT / 'bootstrap/link.sh', 'compiler', obj, compiler],
                       check=True, timeout=60)
        previous = compiler
    equal(emit(compiler, source, folder / 'stage3.o')[0], stage_bytes, 'stages 2 and 3')
    # Rebuild exactly the same source with the policy, then require that
    # executable to regenerate the incumbent's complete compiler object.
    obj = folder / 'original.o'
    policy_bytes, _ = emit(compiler, original, obj)
    compiler = folder / 'measured'
    subprocess.run(['/bin/sh', ROOT / 'bootstrap/link.sh', 'compiler', obj, compiler],
                   check=True, timeout=60)
    equal(emit(compiler, original, folder / 'reproduced.o')[0], expected, 'original bootstrap')
    for path, reference in checked.items():
        equal(emit(compiler, path, folder / 'checked.o', False)[0], reference, path.name)
    return compiler, {
        'measured_compiler_object_sha256': hashlib.sha256(policy_bytes).hexdigest(),
        'scratch_source_bytes': source.stat().st_size,
        'fixed_point_sha256': hashlib.sha256(stage_bytes).hexdigest(),
        'original_object_bytes': len(expected),
        'original_object_sha256': hashlib.sha256(expected).hexdigest(),
    }


def confirm(sample, name, rounds):
    # Pair adjacent runs in alternating order. Require a consistent gain in
    # both orders, beyond 3% and twice the median absolute deviation.
    baseline, candidate = [], []
    for i in range(rounds):
        order = [DEFAULT, name] if i % 2 == 0 else [name, DEFAULT]
        times = {key: sample(key) for key in order}
        baseline.append(times[DEFAULT])
        candidate.append(times[name])
    ratios = [b / c for b, c in zip(baseline, candidate)]
    gain = median(ratios)
    mad = median(abs(r - gain) for r in ratios)
    clear = (gain > 1 + max(.03, 2 * mad)
             and min(median(ratios[i::2]) for i in (0, 1)) > 1
             and sum(r > 1 for r in ratios) * 4 >= 3 * rounds)
    return {'baseline_ns': baseline, 'candidate_ns': candidate,
            'paired_speedups': ratios, 'median': gain, 'mad': mad, 'clear': clear}


def search(work, report, rounds):
    original = work / 'original.fire'
    files = sorted((ROOT / 'bootstrap').glob('*.fire'))
    original.write_bytes(subprocess.check_output(
        ['sed', '/^[[:blank:]]*--/d', *files], env=dict(os.environ, LC_ALL='C')))
    report.update(source_bytes=original.stat().st_size,
                  source_sha256=hashlib.sha256(original.read_bytes()).hexdigest(),
                  installed_sha256=hashlib.sha256(INSTALLED.read_bytes()).hexdigest(),
                  cpus=os.cpu_count(), load_before=os.getloadavg(),
                  machine=platform.platform(), checked=list(CHECKED), candidates={})
    if report['source_bytes'] >= 512 * 1024:
        raise ValueError('original compiler exceeds bootstrap size budget')
    checked = {}
    for name in CHECKED:
        path = ROOT / f'examples/{name}.fire'
        checked[path] = emit(INSTALLED, path, work / 'reference.o', False)[0]
    expected, _ = emit(INSTALLED, original, work / 'reference-compiler.o')
    compilers = {}
    results = {}
    configs = [(n, b) for b in (340, 160) for n in (32, 24, 16, 12, 8)]
    for key in configs:
        label = '%d-%d' % key
        print('validating', label, flush=True)
        try:
            compiler, row = build(work / label, original, key, checked, expected)
        except (subprocess.SubprocessError, ValueError) as error:
            if key == DEFAULT:
                raise
            report['candidates'][label] = {'rejected': str(error)}
            print('rejected', label, error, flush=True)
            continue
        compilers[key] = compiler
        row.update(screen_ns=[])
        report['candidates'][label] = results[key] = row

    def sample(key):
        compiler = compilers[key]
        data, elapsed = emit(compiler, original, work / 'timed.o')
        equal(data, expected, str(key))
        return elapsed

    order = list(compilers)
    report['load_screen'] = os.getloadavg()
    for i in range(4):
        for key in order if i % 2 == 0 else reversed(order):
            results[key]['screen_ns'].append(sample(key))
        if i % 2:
            order = order[1:] + order[:1]
    for row in results.values():
        row['screen_median_ns'] = median(row['screen_ns'])
    finalists = sorted((k for k in order if k != DEFAULT),
                       key=lambda k: results[k]['screen_median_ns'])[:2]
    winner = DEFAULT
    best = 1
    for key in finalists:
        print('confirming', key, flush=True)
        verdict = confirm(sample, key, rounds)
        results[key]['confirmation'] = verdict
        if verdict['clear'] and verdict['median'] > best:
            winner, best = key, verdict['median']
    report['load_after'] = os.getloadavg()
    report['development_choice'] = '%d-%d' % winner
    print('development choice', report['development_choice'], '(no source changes)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='JSON report path')
    parser.add_argument('--rounds', type=int, default=8, help='confirmation pairs per finalist')
    args = parser.parse_args()
    if args.rounds < 4 or args.rounds % 2:
        parser.error('use an even number of rounds >= 4')
    report = {}
    with tempfile.TemporaryDirectory(prefix='fire-self-') as scratch:
        search(Path(scratch), report, args.rounds)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as dest:
        print(json.dumps(report, indent=2), file=dest)


if __name__ == '__main__':
    main()
