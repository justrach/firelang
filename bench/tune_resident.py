#!/usr/bin/env python3
"""Search name lookup, proof, worker and linking settings on historical Fire edits.

Run after sh bootstrap/build.sh --seed in a full checkout. Each run uses
private compiler copies. Only one challenger sees the validation edits.
Add --keep to save a validated profile for resident builds in this checkout.
"""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import select
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter_ns

from build_edits import ROOT, cache_counts, history, resident_session
from tune_gate import assess
from elite_search import CPU, BEHAVIOR, Variant, archive, describe, limit, offspring, seed

TRAIN = ('fdu', 'ffd')
HOLDOUT = ('fgrep', 'fawk')
VARIANTS = ROOT / 'bench/resident_variants'
PROBE = b'''def step(x: u64) : u64 requires x < 10 ensures result < 11 := x + 1
#eval step(3)
'''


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


def prior_signature(root, incumbent):
    """Tie the control to a frozen checkout using the same native compiler."""
    from resident_profile import load, signature
    if load(root) != incumbent.name:
        raise SystemExit('Original checkout has a different resident setting.')
    compiler = '.fire-build/firec'
    if (root / compiler).read_bytes() != (ROOT / compiler).read_bytes():
        raise SystemExit('Original checkout uses a different native compiler.')
    return signature(root)


def measure(work, versions, variants, offset, journal, prior=None, reject=None):
    source = work / 'program.fire'
    reference = work / 'clean'
    clean = Variant().setup(work / 'compiler-clean')
    # Compare against the previous implementation even if a change slows
    # the new tree while its experimental options are switched off.
    config = {v.name: v.setup(work / ('compiler-' + v.name),
                               prior[1] if prior and v == prior[0] else ROOT)
              for v in variants}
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
                # Keep each session's last good output in place, like an
                # editor. Every revision must still match the freshly linked
                # executable and produce fresh proof diagnostics.
                if not i:
                    started = perf_counter_ns()
                    fire, env = config[name]
                    command = [fire, 'build', '--resident', source, '-o', target]
                    sessions[name] = stack.enter_context(resident_session(command, env, work / (name + '.log')))
                status, wall[name], errors = request(sessions[name])
                if not i:
                    wall[name] = (perf_counter_ns() - started) / 1e6
                if status != 'built\n':
                    raise SystemExit(f'{revision} {name} failed.\n{status}{errors}')
                counts[name] = cache_counts(revision, 'resident', errors)
                binaries[name] = target.read_bytes()
            try:
                same_work(revision, counts)
                for name, binary in binaries.items():
                    if not binary or binary != binaries['clean']:
                        raise SystemExit(f'{revision} {name} differs from the fresh build')
                    if i:
                        times[name].append(wall[name])
            except SystemExit as error:
                # Preserve the first failing gate. Inspect both comparisons on
                # the same bytes, without rerunning or recording a timing sample.
                if reject is not None:
                    reject(dict(revision=revision, warmup=i == 0, order=run_order, error=str(error),
                                source=sha256(data).hexdigest(), counters=counts,
                                executables={k: sha256(v).hexdigest() for k, v in binaries.items()},
                                counter_mismatches=[k for k, v in counts.items() if v != counts['default']],
                                executable_mismatches=[k for k, v in binaries.items()
                                                       if not v or v != binaries['clean']]))
                raise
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


def compare(times, incumbent, candidate):
    # Label the paired control consistently even on a later search with
    # an already tuned incumbent. A return to stock must win too.
    return {t: {'clean': row['clean'], 'default': row[incumbent.name],
                'challenger': row[candidate.name]} for t, row in times.items()}


def select_elite(rows, incumbent):
    # Train only. The archive exposes cold-start and worst-edit trade-offs.
    # The promotion objective is faster steady-state editing.
    finalists = [r for r in rows if r['elite'] and r['name'] != incumbent.name]
    if not finalists:
        return None
    return Variant.parse(max(finalists, key=lambda r: r['quality'])['name'])


def series(args):
    cases = {}
    seen = set()
    for tool in TRAIN + HOLDOUT:
        train = tool in TRAIN
        n = args.train_edits if train else args.edits
        skip = 0 if train else args.skip
        snapshots = history(ROOT / f'examples/tools/pure/{tool}.fire', args.at, n + skip)[:n+1]
        for revision, data in snapshots:
            digest = sha256(data).digest()
            if digest in seen:
                raise SystemExit(f'Repeated input at {revision}')
            seen.add(digest)
        cases[tool] = snapshots
    return cases


def replay(report, cases, tools, variants, generation, trial=0, prior=None):
    totals, logs = {}, {}
    for n, tool in enumerate(tools):
        print(f'validation {trial}' if trial else f'generation {generation}', tool, flush=True)
        logs[tool] = []
        with tempfile.TemporaryDirectory(prefix='fire-tune-') as tmp, (report / 'samples.jsonl').open('a') as log:
            def record(row):
                print(json.dumps(dict(row, generation=generation, trial=trial, tool=tool)), file=log, flush=True)
                if 'revision' in row:
                    logs[tool].append(row)

            def reject(row):
                data = dict(row, generation=generation, trial=trial, tool=tool)
                try:
                    (report / 'rejection.json').write_text(json.dumps(data, indent=2) + '\n')
                except OSError as error:
                    print(f'Could not record rejected revision: {error}', file=sys.stderr)

            totals[tool] = measure(Path(tmp), cases[tool], variants, trial + n + generation, record, prior, reject)
    return totals, logs


def validated_edits(cases, trials):
    """Show where aggregate savings came from without using them for selection."""
    rows = []
    for tool in HOLDOUT:
        for i, (rev, _) in enumerate(cases[tool][1:]):
            medians = {mode: median(t[tool][mode][i] for t in trials)
                       for mode in ('clean', 'default', 'challenger')}
            rows.append(dict(tool=tool, revision=rev, **medians))
    return rows


def check_winner(winner, fingerprint):
    """Exercise the actual activation path before saving anything in the checkout."""
    import shutil
    from unittest.mock import patch
    from build_edits import driver
    from check_front_cache import SERIES, dependencies, reuse, session, workers
    from check_resident import CHAIN, EDIT
    from resident_profile import install
    if not __debug__:
        raise RuntimeError('pre-publication checks need Python assertions enabled')
    env = {k: v for k, v in os.environ.items() if not k.startswith('FIRE_')}
    env['FIRE_CACHE_VERIFY'] = '1'
    with patch.dict(os.environ, env, clear=True), tempfile.TemporaryDirectory(prefix='fire-promotion-') as tmp:
        root = Path(tmp) / 'tree'
        fire = driver(ROOT, root)
        shutil.copy2(ROOT / 'bench/resident_profile.py', root / 'bench')
        shutil.copytree(VARIANTS, root / 'bench/resident_variants')
        install(winner.name, 'default', fingerprint, root)
        for target in ('linux-x64', 'macos-arm64', 'windows-x64'):
            with session(fire, 'build', winner.jobs or limit(winner), SERIES,
                         '--target', target, library=True) as edit:
                reuse(edit)
                dependencies(edit)
        with session(fire, 'check', winner.jobs or limit(winner), SERIES) as edit:
            workers(edit)

        def link_smoke():
            with session(fire, 'build', winner.jobs or limit(winner), CHAIN) as edit:
                edit(CHAIN, b'outer(22) = 6\n')
                edit(CHAIN + '-- same object\n', b'outer(22) = 6\n')
                edit(CHAIN.replace(':= 41', ':= 141'), error=b'cannot prove theorem')
                log = edit(EDIT, b'outer(22) = 11\n')
                if os.getenv('FIRE_LIVE_OVERLAP_STATS') and b'resident link: confirmed' not in log:
                    raise RuntimeError('overlap validation did not confirm a provisional object')

        link_smoke()
        # The diagnostic compiler deliberately serializes linking. Also
        # exercise the actual provisional protocol before saving a winner.
        if winner.overlap and sys.platform == 'darwin' and (winner.link or winner.fastlink):
            with patch.dict(os.environ, FIRE_CACHE_VERIFY='0', FIRE_LIVE_OVERLAP_STATS='1'):
                link_smoke()

        text = (root / '.fire-build/firelive.sha256').read_text()
        selected = next((line[8:] for line in text.splitlines() if line.startswith('setting ')), 'default')
        if selected != winner.name:
            raise RuntimeError('verification used a different resident policy')


def retain(result, winner, control, fingerprint, keep):
    from resident_profile import install, load, signature
    if signature() != fingerprint or load() != control.name:
        raise SystemExit('Compiler or local policy changed during the search. Discarding result.')
    if result['accepted']:
        check_winner(winner, fingerprint)
        if keep:
            install(winner.name, control.name, fingerprint)
            return winner.name
    return control.name


def run(args):
    from resident_profile import cpu_count, load, signature
    from elite_report import write_report
    report = args.output
    cases = series(args)
    fingerprint = signature()
    control = Variant.parse(load())
    prior = (control, args.baseline.resolve()) if args.baseline else None
    original = prior_signature(prior[1], control) if prior else None
    initial = (dict.fromkeys([control, *args.candidate]) if args.candidate else seed(control))
    report.mkdir(parents=True, exist_ok=False)
    config = dict(host=platform.platform(), cpus=cpu_count(), at=args.at, rounds=args.rounds,
                  train_edits=args.train_edits, edits=args.edits,
                  skip=args.skip, seed=args.seed, generations=args.generations, children=args.children,
                  commit=subprocess.check_output(['git', '-C', ROOT, 'rev-parse', 'HEAD'], text=True).strip(),
                  incumbent=control.name, baseline_signature=original, initial=[v.name for v in initial], signature=fingerprint, keep=args.keep,
                  retain_output=True,
                  compiler=sha256((ROOT / '.fire-build/firec').read_bytes()).hexdigest(),
                  variants={p.name: sha256(p.read_bytes()).hexdigest() for p in VARIANTS.glob('*.fire')})
    (report / 'config.json').write_text(json.dumps(config, indent=2) + '\n')
    rng = random.Random(args.seed)
    rows, paired = [], {}
    data = dict(host=config['host'], rows=rows, incumbent=control.name, decision=None,
                challenger=None, kept=control.name, cpu_bands=CPU, behavior_bands=BEHAVIOR,
                rounds=args.rounds)
    for generation in range(args.generations):
        batch = initial if generation == 0 else offspring(rows, rng, args.children)
        if not batch:
            break
        # Re-run each parent in the child's batch. A parent may have won a
        # cell on a much quieter machine in a previous generation.
        parents = [p for p in batch.values() if p is not None]
        variants = list(dict.fromkeys([Variant(), control, *batch, *parents]))
        rng.shuffle(variants)
        print('Policies', *(v.name for v in variants), flush=True)
        times, logs = replay(report, cases, TRAIN, variants, generation, prior=prior)
        for v, parent in batch.items():
            row = describe(v, control, logs, parent, generation)
            if parent:
                comparison = describe(v, parent, logs)
                row['vs_parent'] = {k: comparison[k] for k in ('quality', 'cold', 'light', 'heavy', 'worst')}
            rows.append(row)
            if v != control:
                paired[v] = compare(times, control, v)
        archive(rows)
        (report / 'archive.json').write_text(json.dumps(data, indent=2) + '\n')
        write_report(report, data)

    winner = select_elite(rows, control)
    if winner:
        data['challenger'] = winner.name
        print('Frozen challenger', winner.name, flush=True)
        (report / 'screen.json').write_text(json.dumps(dict(challenger=winner.name, ms=paired[winner]), indent=2) + '\n')
        trials = []
        for trial in range(1, args.rounds + 1):
            variants = list(dict.fromkeys([Variant(), control, winner]))
            times, _ = replay(report, cases, HOLDOUT, variants, 0, trial, prior)
            trials.append(compare(times, control, winner))
        result = assess(paired[winner], trials, 'challenger')
        data['validation'] = validated_edits(cases, trials)
        result.update(challenger=winner.name, recommendation=winner.name if result['accepted'] else control.name,
                      default_clean_speedup=result['clean_ms'] / result['default_ms'])
        if prior and prior_signature(prior[1], control) != original:
            raise SystemExit('Original checkout changed during the search. Discarding result.')
        data['kept'] = retain(result, winner, control, fingerprint, args.keep)
        data['decision'] = result
        print(json.dumps(result, indent=2))
        (report / 'decision.json').write_text(json.dumps(result, indent=2) + '\n')
    else:
        print('Incumbent wins every occupied cell. No change.')
    (report / 'archive.json').write_text(json.dumps(data, indent=2) + '\n')
    write_report(report, data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--at', default='c8ec1a52')
    parser.add_argument('--train-edits', type=int, default=3)
    parser.add_argument('--edits', type=int, default=5)
    parser.add_argument('--skip', type=int, default=6, help='reserve the latest revisions for other comparisons')
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--generations', type=int, default=3, help='including the initial population')
    parser.add_argument('--candidate', action='append', type=Variant.parse, metavar='SETTING',
                        help='seed with this setting and the incumbent. Repeat to compare several. '
                             'Use --generations 1 to omit mutations.')
    parser.add_argument('--children', type=int, default=4)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--baseline', type=Path,
                        help='measure the incumbent in a frozen checkout with the same profile and compiler')
    parser.add_argument('--keep', action='store_true', help='automatically keep a validated winner on this machine')
    parser.add_argument('--output', type=Path, required=True, help='new report directory')
    args = parser.parse_args()
    if platform.system() != 'Darwin' and any(v.link for v in args.candidate or ()):
        parser.error('link tuning requires a macOS host')
    if args.train_edits < 2 or args.edits < 3 or args.rounds < 3 or args.skip < 0:
        parser.error('need two development edits, three validation edits and three rounds at minimum')
    if not 1 <= args.generations <= 20 or not 1 <= args.children <= 12:
        parser.error('use 1–20 generations and 1–12 children per generation')
    run(args)


if __name__ == '__main__':
    main()
