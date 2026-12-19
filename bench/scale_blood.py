"""Retired large-input Fire-vs-Blood timing. Not a valid drop-in comparison.

Hard-blocked unless invoked with --allow-retired-synthetic (AGENTS.md rules 4, 12).
Use bench/dropin/test_*.py and bench/dropin/bench_normalized.py instead.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import shutil
from statistics import median
import subprocess as sp
import sys
import tempfile
from time import perf_counter_ns

# The sandboxed worker is a copy of this file with the same two modules beside it.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import scale_tools
import tools_blood

WARMUPS = 2
NORMALIZE = {'ffd': 'sorted-lines', 'fdu': 'size'}


def blood_command(fire):
    tool, *args = fire
    source = ['rows'] if args[-1] == 'rows' else []
    return {
        'fgrep': ['bgrep', '-F', '-c', 'hot,', *source],
        'fawk': ['bawk', '-F', ',', '{s+=$2} END {print s}', *source],
        'ffd': ['bfd', '-H', '-I', '-t', 'f', '-e', 'fire', '.', 'tree'],
        'fdu': ['bdu', '-sb', 'tree'],
        'fjq': ['bjq', *args],
    }[tool]


def worker():
    plan = json.loads(Path('plan.json').read_text())
    env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'HOME': str(HERE)}
    samples = {'fire': [], 'blood': []}
    for i in range(-WARMUPS, plan['rounds']):
        for role in ('fire', 'blood') if i % 2 == 0 else ('blood', 'fire'):
            tool, *args = plan['commands'][role]
            cmd = [plan['paths'][tool], *args]
            start = perf_counter_ns()
            if plan['stream']:
                result = scale_tools.measure(cmd, Path('.'), env, True)
            else:
                # The sandbox already supplies a read-only /dev/null on stdin.
                result = sp.run(cmd, capture_output=True, timeout=120)
            elapsed = (perf_counter_ns() - start) / 1e6
            output = tools_blood.normalized(result.stdout, plan['normalize'])
            if result.returncode or result.stderr or tools_blood.digest(output) != plan['expected_sha256']:
                raise SystemExit(f'{tool}: status {result.returncode}, stdout {output[:60]!r}, '
                                 f'stderr {result.stderr[:200]!r}')
            if i >= 0:
                samples[role].append(elapsed)
    print(json.dumps(samples))


def run(root, args):
    hashes = tools_blood.binaries(root, args.archives)
    for module in (scale_tools, tools_blood):
        shutil.copyfile(module.__file__, root / Path(module.__file__).name)
    paths = {p.name: str(p) for p in (root / 'bin').iterdir()}
    paths.update(cat='/bin/cat', rg=str(Path(shutil.which('rg')).resolve()))
    cases = []
    for label, fire, expected, *stream in scale_tools.cases(root, set(scale_tools.TOOLS), args.quick, True):
        normalize = NORMALIZE.get(fire[0], 'bytes')
        if isinstance(expected, list):
            expected = b''.join(expected)
        case = dict(label=label, commands=dict(fire=fire, blood=blood_command(fire)), stream=any(stream),
                    normalize=normalize,
                    expected_sha256=tools_blood.digest(tools_blood.normalized(expected, normalize)))
        line, = tools_blood.sandbox(root, dict(case, paths=paths, rounds=args.rounds), __file__)
        case['samples_ms'] = samples = json.loads(line)
        case['medians_ms'] = {role: median(values) for role, values in samples.items()}
        ms = case['medians_ms']
        case['blood_over_fire'] = ms['blood'] / ms['fire']
        print(f"{fire[0]:5} {label:>13}  Fire {ms['fire']:9.3f} ms  Blood {ms['blood']:9.3f} ms  "
              f"{case['blood_over_fire']:5.2f}x", flush=True)
        cases.append(case)
    return dict(python=platform.python_version(), os='macOS ' + platform.mac_ver()[0],
                chip=sp.check_output(['sysctl', '-n', 'machdep.cpu.brand_string']).decode().strip(),
                utc=datetime.now(timezone.utc).isoformat(), rounds=args.rounds, warmups=WARMUPS,
                versions=dict({name: version for name, (version, _) in tools_blood.RELEASES.items()},
                              Fire=(tools_blood.ROOT / 'VERSION').read_text().strip()),
                binary_sha256=hashes,
                archive_sha256={name: sha for name, (_, sha) in tools_blood.RELEASES.items()},
                timing='Wall time including startup, output capture and the producer of piped input. '
                       'Every output checked outside timing.',
                cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archives', type=Path, help='Use a directory of pinned tarballs instead of downloading.')
    parser.add_argument('--rounds', type=int, default=6, help='A positive even number.')
    parser.add_argument('--quick', action='store_true', help='Use reduced inputs.')
    parser.add_argument('--out', type=Path, default=tools_blood.ROOT / 'dist/bench/Fire-vs-Blood-scale.json')
    parser.add_argument('--allow-retired-synthetic', action='store_true',
                        help='Required. This harness is retired (tab rewriting, asymmetric flags, synthetic fixtures).')
    args = parser.parse_args()
    if not args.allow_retired_synthetic:
        parser.error('retired synthetic harness; pass --allow-retired-synthetic to run anyway '
                     '(do not cite results; use bench/dropin/ instead)')
    if args.rounds < 2 or args.rounds % 2:
        parser.error('use a positive even number of rounds so each tool goes first equally often')
    if (platform.system(), platform.machine()) != ('Darwin', 'arm64'):
        parser.error('requires Apple Silicon macOS')
    if not shutil.which('rg'):
        parser.error('requires ripgrep, like tools_blood.py')
    with tempfile.TemporaryDirectory(dir=tools_blood.ROOT / '.fire-build', prefix='scale.') as temp:
        data = run(Path(temp).resolve(), args)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, indent=2) + '\n')
    print(args.out)


if __name__ == '__main__':
    if sys.argv[1:] == ['--worker']:
        worker()
    else:
        main()
