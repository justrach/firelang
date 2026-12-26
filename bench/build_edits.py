#!/usr/bin/env python3
"""Time native builds across real revisions of one standalone Fire source.

    python3 -B bench/build_edits.py examples/tools/pure/fgrep.fire --edits 5
    python3 -B bench/build_edits.py examples/tools/pure/fawk.fire --resident --baseline ../before
    python3 -B bench/build_edits.py examples/tools/pure/fawk.fire --resident-baseline ../before

Run after bootstrapping each checkout on macOS or Linux. Use matching compiler and
helper revisions in each checkout. The oldest revision warms a fresh private
cache per checkout. Resident startup and its first build are timed together
in the warmup. Edit timings include checking and linking. Programs are
compared byte for byte and never run.
"""
import argparse
from contextlib import contextmanager, ExitStack, suppress
import os
from pathlib import Path
import platform
import re
import select
import shutil
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
RESIDENTS = {'resident', 'prior_live'}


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


@contextmanager
def resident_session(command, env, log):
    # Independent file offsets let the reader consume just one build's
    # diagnostics at a time without a pipe filling up while we wait.
    with log.open('w') as errors, log.open() as reader:
        proc = subprocess.Popen(command, env=env, text=True, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=errors)
        try:
            yield proc, reader
        finally:
            with suppress(BrokenPipeError):
                proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise SystemExit('Resident driver did not stop on EOF.')
            finally:
                proc.stdout.close()
        extra = reader.read()
        if proc.returncode or extra:
            raise SystemExit(f'Resident driver ended with status {proc.returncode}.\n{extra}')


def cache_counts(revision, name, errors):
    messages = errors
    memory = front = None
    if name in RESIDENTS:
        memory = re.search(r'^resident proofs: hits=(\d+)\n', messages, re.MULTILINE)
        if memory:
            messages = messages[:memory.start()] + messages[memory.end():]
        front = re.search(r'^front cache: (parsed=\d+ typed=\d+ proved=\d+)\n', messages, re.MULTILINE)
        if front:
            messages = messages[:front.start()] + messages[front.end():]
    stats = re.fullmatch(r'(?:function cache: hits=(\d+) misses=(\d+) skipped=(\d+)\n)?'
                         r'proof cache: hits=(\d+) misses=(\d+)\n', messages)
    if not stats or (name in RESIDENTS and not memory):
        raise SystemExit(f'{revision} {name} warned or omitted cache counts:\n{errors}')
    summary = f'proofs {stats[4]} hits, {stats[5]} misses'
    if memory:
        summary += f', {memory[1]} hits in memory'
    if stats[1] is not None:
        summary += f', functions {stats[1]} hits, {stats[2]} misses, {stats[3]} skipped'
    if front:
        summary += f', front {front[1]}'
    return summary


def replay(work, versions, baseline, resident=False, resident_baseline=None):
    current = driver(ROOT, work / 'current')
    commands = {'plain': [current, 'build'], 'incremental': [current, 'build', '--incremental']}
    if baseline:
        old = driver(baseline.resolve(), work / 'baseline')
        commands['previous'] = [old, 'build', '--incremental']
    if resident_baseline:
        prior = driver(resident_baseline.resolve(), work / 'prior')
        commands['prior_live'] = [prior, 'build', '--resident']
    if resident or resident_baseline:
        live = driver(ROOT, work / 'live')
        commands['resident'] = [live, 'build', '--resident']
    with ExitStack() as stack:
        measure(work, versions, commands, stack)


def measure(work, versions, commands, stack):
    samples = {name: [] for name in commands}
    sessions = {}
    source = work / 'program.fire'
    order = list(commands)
    env = {**os.environ, 'FIRE_CACHE_STATS': '1'}
    for i, (revision, data) in enumerate(versions):
        source.write_bytes(data)
        binaries, times, counts = {}, {}, {}
        for name in order:
            output = work / name
            command = [*commands[name], source, '-o', output]
            start = perf_counter_ns()
            if name in RESIDENTS:
                if i == 0:
                    sessions[name] = stack.enter_context(resident_session(command, env, work / f'{name}.log'))
                proc, reader = sessions[name]
                try:
                    proc.stdin.write('build\n')
                    proc.stdin.flush()
                except BrokenPipeError:
                    raise SystemExit(f'{revision} {name} driver exited:\n{reader.read()}')
                if not select.select([proc.stdout], [], [], 600)[0]:
                    raise SystemExit(f'{revision} {name} build timed out:\n{reader.read()}')
                status = proc.stdout.readline()
                times[name] = (perf_counter_ns() - start) / 1e6
                errors = reader.read()
                if status != 'built\n':
                    raise SystemExit(f'{revision} {name} build failed:\n{errors}{status}')
            else:
                run = subprocess.run(command, capture_output=True, text=True, env=env)
                times[name] = (perf_counter_ns() - start) / 1e6
                errors = run.stderr
                if run.returncode or (name == 'plain' and errors):
                    raise SystemExit(f'{revision} {name} failed or warned:\n{errors}{run.stdout}')
            if name != 'plain':
                counts[name] = cache_counts(revision, name, errors)
            binaries[name] = output.read_bytes()
        if len(set(binaries.values())) != 1:
            raise SystemExit(f'{revision} produced different executables')
        if i:
            for name in commands:
                samples[name].append(times[name])
            row = ' '.join(f'{name}={times[name]:.1f}' for name in commands)
            print(revision, row, *(f'{name} ({counts[name]})' for name in commands if name in counts), flush=True)
        else:
            print(revision, 'warmup ms (excluded)', *(f'{name}={times[name]:.1f}' for name in commands), flush=True)
        order = order[1:] + order[:1]
    print('total ms    ', ' '.join(f'{name}={sum(values):.1f}' for name, values in samples.items()))
    print('median ms   ', ' '.join(f'{name}={median(values):.1f}' for name, values in samples.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('source', type=Path, help='standalone Fire file in this repository')
    parser.add_argument('--at', default='HEAD', help='end of history to replay')
    parser.add_argument('--edits', type=int, default=5)
    parser.add_argument('--baseline', type=Path, help='also time this checkout with --incremental')
    parser.add_argument('--resident', action='store_true', help='also reuse one compiler across all revisions')
    parser.add_argument('--resident-baseline', type=Path,
                        help='also time a separate resident session from this checkout as prior_live (implies --resident)')
    args = parser.parse_args()
    if args.edits < 1:
        parser.error('--edits must be positive')
    versions = history(args.source, args.at, args.edits)
    print(platform.system(), platform.machine(), args.source, 'FIRE_JOBS=' + os.getenv('FIRE_JOBS', 'auto'))
    print('Native build wall time in ms. Each row passed executable byte comparison.')
    with tempfile.TemporaryDirectory(prefix='fire-edits-') as folder:
        replay(Path(folder), versions, args.baseline, args.resident, args.resident_baseline)


if __name__ == '__main__':
    main()
