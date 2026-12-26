#!/usr/bin/env python3
"""Time native builds across real revisions of one standalone Fire source.

    python3 -B bench/build_edits.py examples/tools/pure/fgrep.fire --edits 5
    python3 -B bench/build_edits.py examples/tools/pure/fawk.fire --baseline ../before

Run after bootstrapping each checkout on macOS or Linux. Use matching compiler and
helper revisions in each checkout. The oldest revision warms a fresh private
cache per checkout. Timings include checking and linking. Programs are
compared byte for byte and never run.
"""
import argparse
import os
from pathlib import Path
import platform
import re
import shutil
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]


def history(source, revision, edits):
    def git(*args):
        return subprocess.check_output(['git', '-C', ROOT, *args])

    path = source.resolve().relative_to(ROOT).as_posix()
    commits = git('log', '--no-merges', '--format=%H', '-n', str(edits + 1),
                  '--end-of-options', revision, '--', path).decode().splitlines()
    if len(commits) != edits + 1:
        raise SystemExit(f'Need {edits + 1} revisions of {path}. Fetch more history or use fewer edits.')
    return [(c[:12], git('show', f'{c}:{path}')) for c in reversed(commits)]


def driver(root, dest):
    for folder in ('bootstrap', 'runtime', 'std', 'examples/tools/core'):
        shutil.copytree(root / folder, dest / folder)
    (dest / 'bench').mkdir()
    (dest / '.fire-build').mkdir(mode=0o700)
    for name in ('fire', 'firec', 'VERSION', 'bench/levenshtein.m', '.fire-build/firec'):
        shutil.copy2(root / name, dest / name)
    return dest / 'fire'


def replay(work, versions, baseline):
    current = driver(ROOT, work / 'current')
    commands = {'plain': [current, 'build'], 'incremental': [current, 'build', '--incremental']}
    if baseline:
        old = driver(baseline.resolve(), work / 'baseline')
        commands['previous'] = [old, 'build', '--incremental']
    samples = {name: [] for name in commands}
    source = work / 'program.fire'
    order = list(commands)
    env = {**os.environ, 'FIRE_CACHE_STATS': '1'}
    for i, (revision, data) in enumerate(versions):
        source.write_bytes(data)
        binaries, times, counts = {}, {}, {}
        for name in order:
            output = work / name
            start = perf_counter_ns()
            run = subprocess.run([*commands[name], source, '-o', output], capture_output=True, text=True, env=env)
            times[name] = (perf_counter_ns() - start) / 1e6
            stats = re.fullmatch(r'(?:function cache: hits=(\d+) misses=(\d+) skipped=(\d+)\n)?'
                                 r'proof cache: hits=(\d+) misses=(\d+)\n', run.stderr)
            if run.returncode or (name == 'plain' and run.stderr) or (name != 'plain' and not stats):
                raise SystemExit(f'{revision} {name} failed or warned:\n{run.stderr}{run.stdout}')
            if stats:
                counts[name] = f'proofs {stats[4]} hits, {stats[5]} misses'
                if stats[1] is not None:
                    counts[name] += f', functions {stats[1]} hits, {stats[2]} misses, {stats[3]} skipped'
            binaries[name] = output.read_bytes()
        if len(set(binaries.values())) != 1:
            raise SystemExit(f'{revision} produced different executables')
        if i:
            for name in commands:
                samples[name].append(times[name])
            row = ' '.join(f'{name}={times[name]:.1f}' for name in commands)
            print(revision, row, *(f'{name} ({counts[name]})' for name in commands if name in counts), flush=True)
        else:
            print(revision, 'warmup', flush=True)
        order = order[1:] + order[:1]
    print('total ms    ', ' '.join(f'{name}={sum(values):.1f}' for name, values in samples.items()))
    print('median ms   ', ' '.join(f'{name}={median(values):.1f}' for name, values in samples.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('source', type=Path, help='standalone Fire file in this repository')
    parser.add_argument('--at', default='HEAD', help='end of history to replay')
    parser.add_argument('--edits', type=int, default=5)
    parser.add_argument('--baseline', type=Path, help='also time this checkout with --incremental')
    args = parser.parse_args()
    if args.edits < 1:
        parser.error('--edits must be positive')
    versions = history(args.source, args.at, args.edits)
    print(platform.system(), platform.machine(), args.source, 'FIRE_JOBS=' + os.getenv('FIRE_JOBS', 'auto'))
    print('Native build wall time in ms. Each row passed executable byte comparison.')
    with tempfile.TemporaryDirectory(prefix='fire-edits-') as folder:
        replay(Path(folder), versions, args.baseline)


if __name__ == '__main__':
    main()
