"""Manual macos-26 workflow. Prepare each suite before opening its idle window.

A session qualifies only if both windows pass. Each session keeps its idle
log even on failure. Never select individual rounds for low load.
"""
import argparse
from contextlib import ExitStack
import gzip
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import check_audit_policy as audit
import mac_idle
from check_1brc import exact
from dropin import build_blood_dev
from hbench import run as hbench

BLOOD = '889a66e2328fad7e34522456217e9d1ddb73f9c4'
INPUTS = Path('docs/evidence/0.0.3.13/inputs.json')
OUT = Path('evidence')
PYTHON = [sys.executable, '-uB']
TOOL_SUITES = {'tools': None, 'tools-single': 'held-1', 'tools-four': 'held-4',
               'tools-primary': 'primary', 'tools-grep-definitions': 'grep-definitions', 'tools-complete': 'complete'}
VERIFIED_SESSIONS = ('primary', 'grep-definitions', 'complete')
HELD_SINGLE = ('held-1', 1, [])
HELD_FOUR = ('held-4', 4, ['--parallel-only'])
GREP_DEFINITIONS = ('grep-definitions', 4, ['--parallel-only', '--grep-definitions'])
EVERYDAY_AWK = ('everyday-awk', 1, ['--everyday-awk'])
FIRE_TOOLS = Path('.fire-build/tools')
STALE_BEFORE_LAUNCH = build_blood_dev.STALE_BEFORE_LAUNCH
MAX_DEV_BUILDS = 4


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def download(path, pin):
    subprocess.run(['curl', '--proto', '=https', '--retry', '3', '--max-time', '900',
                    '-fsSL', '-o', path, pin['url']], check=True)
    actual = digest(path)
    print(pin['url'], actual)
    if actual != pin['sha256']:
        raise SystemExit(f'{path.name}: expected {pin["sha256"]}, refusing changed input')


def disclose(source, binary):
    proof = subprocess.check_output(['./firec', '--axioms', source], text=True)
    (OUT / f'{source.stem}.axioms').write_text(proof)
    if (not {'mode: checked', 'proof: verified', 'non_standard_symbols: none'} <= set(proof.splitlines())
            or 'fire_tools_' in proof):
        raise SystemExit(proof)
    with (OUT / f'{source.stem}.symbols').open('x') as log:
        for cmd in (['nm'], ['nm', '-u'], ['otool', '-L']):
            subprocess.run([*cmd, binary], stdout=log, check=True)
    report = audit.Report()
    audit.check_binary(report, binary, source.stem)
    if any(status != 'PASS' for _, status, _ in report.rows):
        raise SystemExit(f'{source}: failed binary audit')
    print(source, digest(source), binary, digest(binary))


def session(name, command, *, first=False, attempt=1, verify_blood_dev=None):
    # Even the version probes of the external binaries get no Actions environment.
    home = Path(os.environ['RUNNER_TEMP']) / (name if attempt == 1 else f'{name}-{attempt}')
    home.mkdir()
    env = dict(PATH=os.environ['PATH'], HOME=str(home), TMPDIR=str(home) + '/')
    # The first session follows corpus extraction, which can keep a hosted
    # Mac busy for over ten minutes. Later sessions wait up to five minutes.
    # There is still only one launch and one postflight window per session.
    attempts = 40 if first else 10
    watch = ['--diagnose-load', '--verify-blood-dev', verify_blood_dev] if verify_blood_dev else []
    return subprocess.run([*PYTHON, 'bench/mac_idle.py', '--log', OUT / f'{name}.idle.jsonl',
                           '--min-idle', '90', '--median-idle', '95', '--attempts', str(attempts),
                           *watch, '--', *PYTHON, *command], env=env).returncode


def fetch_held(tmp):
    # Registry indexes change. Freeze the same manifest for both runs.
    subprocess.run([*PYTHON, 'bench/dropin/bench_corpora.py', 'fetch', '--root', tmp,
                    '--splits', 'held'], check=True)
    shutil.copyfile(tmp / 'held/manifest.json', OUT / 'manifest.json')


def build_blood(tmp, ref, *, jobs=1):
    blood = tmp / 'blood'
    cmd = [*PYTHON, 'bench/dropin/build_blood_dev.py', blood, '--ref', ref]
    if jobs != 1:
        cmd.extend(['--jobs', str(jobs)])
    subprocess.run(cmd, check=True)
    shutil.copyfile(blood / 'provenance.json', OUT / 'blood.json')


def normalized(tmp, label, n, options):
    return ['bench/dropin/bench_normalized.py', '--corpus-root', tmp, '--split', 'held',
            '--candidate-dir', FIRE_TOOLS, '--blood-dir', tmp / 'blood', '--locale', 'C',
            '--warmups', '2', '--rounds', '6', '--threads', str(n),
            '--out', OUT / f'{label}.json', *options]


def sample_verified(tmp, name):
    # Recheck the live tip inside the idle window, immediately before launch.
    # Run the requested reports exactly once, even if the first fails parity.
    try:
        build_blood_dev.verify_dev(tmp / 'blood')
    except build_blood_dev.DevMoved as moved:
        print(moved, file=sys.stderr)
        return STALE_BEFORE_LAUNCH
    if name == 'grep-definitions':
        commands = [normalized(tmp, *GREP_DEFINITIONS)]
    elif name == 'complete':
        # All four reports share one pair of idle windows and the same five binaries.
        commands = [normalized(tmp, *report) for report in (HELD_FOUR, HELD_SINGLE, GREP_DEFINITIONS, EVERYDAY_AWK)]
    elif name == 'primary':
        commands = [normalized(tmp, 'primary-4', 4, ['--parallel-only', '--only', 'fd']),
                    normalized(tmp, 'primary-1', 1, ['--only', 'awk', '--only', 'jq', '--only', 'grep', '--only', 'du'])]
    else:
        raise ValueError(f'unknown session: {name}')
    # No benchmark exit code, even 76, can request another launch.
    failed = False
    for command in commands:
        failed |= subprocess.run([*PYTHON, *command]).returncode != 0
    return int(failed)


def prebuild_activity():
    # Take one diagnostic window after Fire tests and extraction. Resolving
    # dev afterwards keeps this observation outside the freshness interval.
    values = [mac_idle.sample(5) for _ in range(6)]
    with (OUT / 'prebuild.json').open('x') as log:
        json.dump(dict(source='iostat', interval=5, idle_pct=values,
                       cpu_pct_per_core=mac_idle.mac_cpu_groups()), log)
        log.write('\n')
    print('Before Blood build, diagnostic idle percentages', values)


def verified_session(tmp, name):
    for attempt in range(1, MAX_DEV_BUILDS + 1):
        # Leave the checkout and private compiler databases alone until
        # after the session. Unlinking them just before iostat can leave
        # filesystem work competing with the measurement.
        with ExitStack() as cleanup:
            if os.environ.get('FIRE_MEASURE_MACOS_SOURCE') == '1':
                build_blood_dev.build(tmp / 'blood', 'dev', jobs=2, macos_source=True,
                                      shared_stage=True, cleanup=cleanup)
                shutil.copyfile(tmp / 'blood/provenance.json', OUT / 'blood.json')
            else:
                build_blood(tmp, 'dev', jobs=2)
            # Avoid waiting for a quiet Mac if the build is already stale.
            # sample_verified still verifies the live tip immediately before timing.
            try:
                build_blood_dev.verify_dev(tmp / 'blood')
            except build_blood_dev.DevMoved as moved:
                record = 'before-idle.txt'
                print(f'Skipping idle check for build {attempt}: {moved}', file=sys.stderr)
                with (OUT / record).open('x') as log:
                    print(moved, file=log)
                rc = STALE_BEFORE_LAUNCH
            else:
                record = f'{name}.idle.jsonl'
                rc = session(name, [__file__, f'sample-{name}', tmp], first=True, attempt=attempt,
                             verify_blood_dev=tmp / 'blood')
        if rc != STALE_BEFORE_LAUNCH or attempt == MAX_DEV_BUILDS:
            return rc
        # A slow build or the wait for a quiet host can outlast a dev tip.
        # Keep all receipts. Reuse the same inputs and require a new idle window.
        archive = OUT / f'stale-{attempt}'
        archive.mkdir()
        for filename in ('blood.json', record):
            (OUT / filename).rename(archive / filename)
        (tmp / 'blood').rename(tmp / f'stale-{attempt}')


def tools(tmp, only=None):
    if os.environ.get('FIRE_MEASURE_MACOS_SOURCE') == '1' and only not in VERIFIED_SESSIONS:
        raise SystemExit('Direct Blood builds require tools-primary, tools-grep-definitions or tools-complete '
                         'for live dev verification')
    fire = FIRE_TOOLS
    fire.mkdir(exist_ok=True)
    for tool in audit.BLOOD_CLIS:
        # Let the host settle after extraction during the longer suites.
        # Keep the fd tests with buffering deadlines ahead of that activity.
        if only in VERIFIED_SESSIONS and tool == 'fgrep':
            fetch_held(tmp)
        source = Path(f'examples/tools/pure/{tool}.fire')
        subprocess.run(['./firec', 'build', '--release', source, '-o', fire / tool], check=True)
        disclose(source, fire / tool)
        subprocess.run([*PYTHON, f'bench/dropin/test_{tool}.py', fire / tool], check=True)

    if only in VERIFIED_SESSIONS:
        if os.environ.get('FIRE_MEASURE_MACOS_SOURCE') == '1':
            prebuild_activity()
        return verified_session(tmp, only)

    # Resolve once, then use the same five binaries for every session.
    build_blood(tmp, os.environ.get('FIRE_MEASURE_BLOOD_REF') or BLOOD)
    fetch_held(tmp)

    # bench_normalized writes the complete report (including recursive grep
    # order diagnostics) before returning a failure for any excluded workload.
    failed = False
    for label, n, options in (HELD_SINGLE, HELD_FOUR, EVERYDAY_AWK, GREP_DEFINITIONS):
        if only is not None and label != only:
            continue
        rc = session(label, normalized(tmp, label, n, options),
                     first=label == 'held-1' or only is not None)
        failed |= rc != 0
    return int(failed)


def weather(tmp, pins):
    # Reproduce the station/date/flag selection in the published receipt.
    for name in ('ghcnd-stations.txt', '2023.csv.gz', '2024.csv.gz'):
        download(tmp / name, pins['source_files'][name])
    with (tmp / 'ghcnd-stations.txt').open('rb') as stations:
        labels = {s[:11]: s[41:71].strip().replace(b';', b',') + b' [' + s[:11] + b']' for s in stations}
    data = tmp / 'measurements.txt'
    with data.open('xb') as out:
        for year in (2023, 2024):
            with gzip.open(tmp / f'{year}.csv.gz') as rows:
                for line in rows:
                    if line.startswith((b'USC', b'USW')) and b',TMAX,' in line:
                        station, _, _, value, m, q, flag = line.rstrip(b'\r\n').split(b',')[:7]
                        if m.strip() or q.strip() or flag not in (b'0', b'1', b'7', b'A', b'K', b'R', b'W', b'X'):
                            continue
                        t = int(value)
                        if t != -9999:
                            out.write(labels[station] + (b';-' if t < 0 else b';') + b'%d.%d\n' % divmod(abs(t), 10))
    if digest(data) != pins['sha256']:
        raise SystemExit('NOAA conversion differs from the pinned observations')
    print(pins['dataset_doi'], pins['rows'], pins['sha256'])
    source = Path('bench/1brc/1brc.fire')
    binary = tmp / '1brc'
    subprocess.run(['./firec', 'build', '--release', source, '-o', binary], check=True)
    disclose(source, binary)
    expected = exact(data.read_bytes())
    (OUT / 'weather.reference').write_bytes(expected)
    if subprocess.check_output([binary, data]) != expected:
        raise SystemExit('1brc disagrees with the integer reference')
    return session('weather', [__file__, 'sample-weather', str(tmp)])


def kernels(tmp):
    if len(hbench.BENCHES) != 20:
        raise SystemExit('expected all 20 hbench kernels')
    hbench.BUILD.mkdir(exist_ok=True)
    plan = {}
    for name in hbench.BENCHES:
        fire, c = (hbench.build(lang, name, None, str(tmp)) for lang in ('fire', 'c'))
        disclose(hbench.HERE / f'{name}.fire', fire)
        with (OUT / f'{name}.c.symbols').open('x') as log:
            for cmd in (['nm'], ['otool', '-L']):
                subprocess.run([*cmd, c], stdout=log, check=True)
        print(c, digest(c))
        expected = subprocess.check_output([c], timeout=hbench.TIMEOUT_S)
        if (not expected.startswith(b'RESULT=') or len(expected.splitlines()) != 1
                or subprocess.check_output([fire], timeout=hbench.TIMEOUT_S) != expected):
            raise SystemExit(f'{name}: Fire and C disagree before timing')
        plan[name] = dict(fire=str(fire), c=str(c), result=expected.decode().strip())
    (OUT / 'hbench.parity.json').write_text(json.dumps(plan, indent=2) + '\n')
    return session('hbench', [__file__, 'sample-hbench', str(tmp)])


def sample(suite, tmp):
    # Keep every observation, including the warmup. Fail at the first drift.
    if suite == 'hbench':
        plan = json.loads((OUT / 'hbench.parity.json').read_text())
    else:
        rows = importlib.import_module('1brc.run')
        plan = {'1brc': {'fire': tmp / '1brc', 'result': digest(OUT / 'weather.reference')}}
    with (OUT / f'{suite}.jsonl').open('x') as log:
        for name, case in plan.items():
            expected = case.pop('result')
            for i in range(6):
                for lang, path in case.items():
                    if suite == 'hbench':
                        wall, cpu, result = hbench.once(Path(path), hbench.TIMEOUT_S, (expected + '\n').encode())
                    else:
                        wall, cpu = rows.once([path, tmp / 'measurements.txt'], tmp / 'actual')
                        result = digest(tmp / 'actual')
                    print(json.dumps(dict(case=name, language=lang, warmup=i == 0, round=i,
                                          wall_ms=wall, cpu_ms=cpu, result=result, matched=result == expected)),
                          file=log, flush=True)
                    if result != expected:
                        raise SystemExit(f'{name}: {lang} output changed')


def direct_tools(only):
    # Keep the large corpus and private build trees outside the runner
    # workspace. Receipts remain in evidence/ even if preparation fails.
    folder = subprocess.check_output(['/usr/bin/getconf', 'DARWIN_USER_TEMP_DIR'], text=True).strip()
    if not Path(folder).is_absolute():
        raise SystemExit('expected an absolute Darwin temporary directory')
    with TemporaryDirectory(prefix='fire-compare-', dir=folder) as tmp:
        return tools(Path(tmp), only=only)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    verified = {f'sample-{name}': name for name in VERIFIED_SESSIONS}
    parser.add_argument('suite', choices=[*TOOL_SUITES, 'hbench', 'weather', 'sample-hbench', 'sample-weather',
                                          *verified])
    parser.add_argument('tmp', nargs='?', type=Path)
    args = parser.parse_args()
    if args.suite in verified:
        sys.exit(sample_verified(args.tmp, verified[args.suite]))
    if args.suite.startswith('sample-'):
        sample(args.suite.removeprefix('sample-'), args.tmp)
    elif TOOL_SUITES.get(args.suite) in VERIFIED_SESSIONS and os.environ.get('FIRE_MEASURE_MACOS_SOURCE') == '1':
        sys.exit(direct_tools(TOOL_SUITES[args.suite]))
    else:
        work = Path(os.environ['RUNNER_TEMP']) / ('prepare-' + args.suite)
        work.mkdir()
        inputs = json.loads(INPUTS.read_text())
        if args.suite in TOOL_SUITES:
            sys.exit(tools(work, only=TOOL_SUITES[args.suite]))
        if args.suite == 'hbench':
            sys.exit(kernels(work))
        sys.exit(weather(work, inputs['weather']))
