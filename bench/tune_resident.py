#!/usr/bin/env python3
"""Search proof-emission variants and worker counts on historical Fire edits.

Run after sh bootstrap/build.sh --seed in a full checkout. Each run uses
private compiler copies. Output is a new report directory, never an edit
to the installed compiler. Only one challenger sees the validation edits.
"""
import argparse
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
import json
import math
import os
from pathlib import Path
import platform
import select
import shutil
import subprocess
import tempfile
from time import perf_counter_ns

from build_edits import ROOT, cache_counts, driver, history, resident_session
from tune_gate import assess

TRAIN = ('fdu', 'ffd')
HOLDOUT = ('fgrep', 'fawk')
VARIANTS = ROOT / 'bench/resident_variants'
PROBE = b'''def step(x: u64) : u64 requires x < 10 ensures result < 11 := x + 1
#eval step(3)
'''


@dataclass(frozen=True)
class Variant:
    emit: bool = False
    scan: bool = False
    jobs: int = 0

    @property
    def name(self):
        parts = ['emit'] if self.emit else []
        if self.scan:
            parts.append('scan')
        if self.jobs:
            parts.append(f'j{self.jobs}')
        return '-'.join(parts) or 'default'

    def setup(self, dest):
        fire = driver(ROOT, dest)
        for name in ('emit', 'scan'):
            if getattr(self, name):
                shutil.copyfile(VARIANTS / f'{name}.fire', dest / f'bootstrap/live/tune_{name}.fire')
        env = {key: value for key, value in os.environ.items() if not key.startswith('FIRE_')}
        env['FIRE_CACHE'] = env['FIRE_CACHE_STATS'] = '1'
        if self.jobs:
            env['FIRE_JOBS'] = str(self.jobs)
        return fire, env


def request(session):
    proc, log = session
    start = perf_counter_ns()
    try:
        proc.stdin.write('build\n')
        proc.stdin.flush()
    except BrokenPipeError:
        raise SystemExit(f'Resident compiler exited.\n{log.read()}')
    if not select.select([proc.stdout], [], [], 600)[0]:
        raise SystemExit(f'Resident compiler timed out.\n{log.read()}')
    status = proc.stdout.readline()
    return status, (perf_counter_ns() - start) / 1e6, log.read()


def clean_build(fire, env, source, target):
    target.unlink(missing_ok=True)
    start = perf_counter_ns()
    run = subprocess.run([fire, 'build', source, '-o', target], env=env,
                         text=True, capture_output=True, timeout=600)
    ms = (perf_counter_ns() - start) / 1e6
    if run.returncode or run.stderr:
        raise SystemExit(f'Clean build failed or warned.\n{run.stderr}{run.stdout}')
    return target.read_bytes(), ms


def same_work(revision, counts):
    control = counts['default']
    if ', functions ' not in control or ', front ' not in control:
        raise SystemExit(f'{revision} missing function or front-end counters')
    for name, summary in counts.items():
        if summary != control:
            raise SystemExit(f'{revision} cache counts differ for {name}.\n{control}\n{summary}')


def measure(work, versions, variants, offset, journal):
    source = work / 'program.fire'
    reference = work / 'clean'
    clean = Variant().setup(work / 'compiler-clean')
    config = {v.name: v.setup(work / ('compiler-' + v.name)) for v in variants}
    order = ['clean', *config]
    times = {name: [] for name in order}
    sessions = {}
    with ExitStack() as stack:
        for i, (revision, data) in enumerate(versions):
            source.write_bytes(data)
            binaries, wall, counts = {}, {}, {}
            shift = (offset + i) % len(order)
            run_order = order[shift:] + order[:shift]
            if offset % 2:
                run_order.reverse()
            for name in run_order:
                target = work / name
                if name == 'clean':
                    binaries[name], wall[name] = clean_build(*clean, source, target)
                    continue
                target.unlink(missing_ok=True)
                if not i:
                    fire, env = config[name]
                    command = [fire, 'build', '--resident', source, '-o', target]
                    sessions[name] = stack.enter_context(resident_session(command, env, work / (name + '.log')))
                status, wall[name], errors = request(sessions[name])
                if status != 'built\n':
                    raise SystemExit(f'{revision} {name} failed.\n{status}{errors}')
                counts[name] = cache_counts(revision, 'resident', errors)
                binaries[name] = target.read_bytes()
            same_work(revision, counts)
            for name, binary in binaries.items():
                if not binary or binary != binaries['clean']:
                    raise SystemExit(f'{revision} {name} differs from the fresh build')
                if i:
                    times[name].append(wall[name])
            journal(dict(revision=revision, warmup=i == 0, order=run_order, ms=wall, counters=counts,
                         source=sha256(data).hexdigest(), executable=sha256(binaries['clean']).hexdigest()))
            print(revision, 'warmup' if not i else 'edit', 'matched', len(binaries), 'executables', flush=True)

        # Challenge the same live sessions after timing. Never accept a broken
        # contract or replace the last successful build on a failed edit.
        source.write_bytes(PROBE)
        good, _ = clean_build(*clean, source, reference)
        counts = {}
        for name, session in sessions.items():
            status, _, info = request(session)
            if status != 'built\n' or (work / name).read_bytes() != good:
                raise SystemExit(f'{name} failed the valid control.\n{info}')
            counts[name] = cache_counts('probe', 'resident', info)
        same_work('probe', counts)
        source.write_bytes(PROBE.replace(b'x + 1', b'x + 2'))
        for name, session in sessions.items():
            status, _, info = request(session)
            if status != 'failed\n' or 'cannot prove postcondition' not in info or (work / name).read_bytes() != good:
                raise SystemExit(f'{name} failed the contract mutation check.\n{info}')
        journal(dict(mutation_passed=list(sessions), control=counts))
    return times


def shortlist(screen, candidates):
    # Give each project equal weight regardless of absolute compilation cost.
    def cost(v):
        return math.prod(sum(row[v.name]) / sum(row['default']) for row in screen.values())
    return min((v for v in candidates if v != Variant()), key=cost)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--at', default='c8ec1a52')
    parser.add_argument('--train-edits', type=int, default=3)
    parser.add_argument('--edits', type=int, default=5)
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--output', type=Path, required=True, help='new report directory')
    args = parser.parse_args()
    if args.train_edits < 2 or args.edits < 3 or args.rounds < 3:
        parser.error('need at least two development edits, three validation edits and three rounds')
    candidates = [Variant(*p) for p in product((False, True), (False, True), (0, 4, 8))]
    cases = {tool: history(ROOT / f'examples/tools/pure/{tool}.fire', args.at,
                           args.train_edits if tool in TRAIN else args.edits) for tool in TRAIN + HOLDOUT}
    seen = set()
    for versions in cases.values():
        for rev, data in versions:
            digest = sha256(data).digest()
            if digest in seen:
                raise SystemExit(f'Repeated input at {rev}')
            seen.add(digest)
    report = args.output
    report.mkdir(parents=True, exist_ok=False)
    config = dict(host=platform.platform(), cpus=os.cpu_count(), at=args.at, rounds=args.rounds,
                  commit=subprocess.check_output(['git', '-C', ROOT, 'rev-parse', 'HEAD'], text=True).strip(),
                  candidates=[v.name for v in candidates], compiler=sha256((ROOT / '.fire-build/firec').read_bytes()).hexdigest(),
                  variants={p.name: sha256(p.read_bytes()).hexdigest() for p in VARIANTS.glob('*.fire')})
    (report / 'config.json').write_text(json.dumps(config, indent=2) + '\n')

    def replay(tools, variants, trial):
        totals = {}
        for n, tool in enumerate(tools):
            print('screen' if not trial else f'validation {trial}', tool, flush=True)
            with tempfile.TemporaryDirectory(prefix='fire-tune-') as tmp, (report / 'samples.jsonl').open('a') as log:
                def record(row):
                    print(json.dumps(dict(row, trial=trial, tool=tool)), file=log, flush=True)
                totals[tool] = measure(Path(tmp), cases[tool], variants, trial + n, record)
        return totals

    screen = replay(TRAIN, candidates, 0)
    winner = shortlist(screen, candidates)
    print('Frozen challenger', winner.name, flush=True)
    (report / 'screen.json').write_text(json.dumps(dict(challenger=winner.name, ms=screen), indent=2) + '\n')
    trials = [replay(HOLDOUT, [Variant(), winner], trial) for trial in range(1, args.rounds + 1)]
    result = assess(screen, trials, winner.name)
    result.update(challenger=winner.name, recommendation=winner.name if result['accepted'] else 'default',
                  default_clean_speedup=result['clean_ms'] / result['default_ms'])
    (report / 'decision.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
