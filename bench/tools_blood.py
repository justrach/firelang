"""Retired synthetic Fire-vs-Blood timing. Not a valid drop-in comparison.

Hard-blocked unless invoked with --allow-retired-synthetic (AGENTS.md rules 4, 12).
Use bench/dropin/test_*.py and bench/dropin/bench_normalized.py instead.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import itertools
import json
from pathlib import Path
import platform
import shutil
from statistics import median
import subprocess as sp
import sys
import tarfile
import tempfile
from time import perf_counter_ns

# SHA256SUMS.txt under https://blood-lang.org/releases/<tool>/v<version>/
RELEASES = {
    'bgrep': ('0.1.7', '703ec8375514d3df9766e55b6d1fb4808be2fe4a436f2adfa0be6fab77621880'),
    'bfd':   ('0.1.2', '98f58a5f0cd5b16379774e23f280b5c733b6664d188457c47eda6b57d6185a07'),
    'bdu':   ('0.1.1', 'a38e2f7dbdbd5981c7fcfeecd1b9e95b36fbba3410e3356ab765a8fdd3b3203e'),
    'bjq':   ('0.1.1', '925d9e7f916bc19da97105fc5376711c7f9c6b9102b64bdc4a0285b6b08f550f'),
    'bawk':  ('0.1.1', '769563443294f135e85c322ff4a4e6b79a1f6188ca4f543e85c234d59cece025'),
}
ROOT = Path(__file__).resolve().parents[1]
ROLES = ['fire', 'blood', 'reference']
ORDERS = list(itertools.permutations(ROLES))
WARMUPS = 3


def digest(data):
    return hashlib.sha256(data).hexdigest()


def binaries(root, archives):
    # Build a private copy so simultaneous builds cannot switch our tools mid-run.
    build = root / 'build'
    out = root / 'bin'
    out.mkdir()
    for sub in ['harness/base.fire', '.fire-build/firec']:
        (build / sub).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / sub, build / sub)
    shutil.copytree(ROOT / 'examples/tools', build / 'examples/tools')
    sp.run([build / 'examples/tools/build.sh'], cwd=build, check=True)
    for name, (version, expected) in RELEASES.items():
        fire = 'f' + name[1:]
        shutil.copy2(build / '.fire-build/tools' / fire, out / fire)
        filename = f'{name}-{version}-macos-arm64.tar.gz'
        archive = (archives or root) / filename
        if not archives:
            url = f'https://blood-lang.org/releases/{name}/v{version}/{filename}'
            sp.run(['/usr/bin/curl', '-q', '--proto', '=https', '-fsSL', '--max-time', '60',
                    '--max-filesize', '15000000', '--retry', '2', '-o', archive, url], check=True)
        if digest(archive.read_bytes()) != expected:
            raise SystemExit(f'Checksum mismatch for {filename}')
        with tarfile.open(archive, 'r:gz') as tar:
            item = tar.getmember(name)
            if not item.isfile() or item.size > 20_000_000:
                raise SystemExit(f'Invalid archive member {name}')
            (out / name).write_bytes(tar.extractfile(item).read())
        (out / name).chmod(0o500)
        sp.run(['/usr/bin/codesign', '--verify', out / name], check=True)
    return {f.name: digest(f.read_bytes()) for f in out.iterdir()} | {
        'firec': digest((build / '.fire-build/firec').read_bytes())}


def task(name, fire, reference, expected, norm='bytes', group='Extra', label=None):
    blood = 'b' + fire[0][1:]
    if blood == 'bdu':
        other = [blood, '-sb', fire[1]]
    else:
        other = [blood, *[a for a in reference[1:] if a != '--no-config']]
    return dict(group=group, name=name, fire=fire[0], blood=blood, reference=label or reference[0],
                commands=dict(fire=fire, blood=other, reference=reference), normalize=norm,
                expected_sha256=digest(expected))


def canonical(p):
    from tools import suite
    cases = []
    descriptions = dict(fgrep='Count matching lines in 262,144 lines', ffd='List 1,200 matching files',
                        fdu='Sum logical sizes of 1,200 files', fjq='Extract 12,000 JSON strings',
                        fawk='Sum a column of 200,000 rows')

    def collect(folder, command, reference, expected, normalize=None, label=None):
        norm = 'bytes'
        if command[0] == 'ffd':
            norm = 'sorted-lines'
            expected = b'\n'.join(expected) + b'\n'
        if command[0] == 'fdu':
            norm = 'size'
        cases.append(task(descriptions[command[0]], command, reference, expected, norm, 'Fire', label))

    suite(p, collect)
    return cases


def extra(p):
    names = []
    # Same explicit file arguments for every searcher. Every file has a match.
    for i in range(2530):
        path = f'src/dir{i // 100:02}/unit{i:04}.rs'
        sub = p / path
        sub.parent.mkdir(parents=True, exist_ok=True)
        sub.write_bytes(b'// ordinary line of text\n' * (22 + i % 73) + b'fn run() {}\n' +
                        b'let value = 1;\n' * (10 + i % 48))
        names.append(path)
    cases = []
    for desc, flags, pattern, suffix in [
            ('Print literal matches', [], 'fn ', ':fn run() {}'),
            ('List matching paths', ['-l'], 'fn', ''),
            ('Count matches per file', ['-c'], 'fn', ':1')]:
        expected = ''.join(f'{path}{suffix}\n' for path in names).encode()
        cases.append(task(f'{desc} in 2,530 files', ['fgrep', *flags, pattern, *names],
                          ['rg', '--no-config', '-F', *flags, pattern, *names], expected, 'sorted-lines'))
    (p / 'large').write_bytes((p / 'lines').read_bytes() * 16)
    cases.append(task('Count matching lines in 4,194,304 lines', ['fgrep', '-c', 'fn ', 'large'],
                      ['rg', '--no-config', '-F', '-c', 'fn ', 'large'], b'1048576\n'))

    jpg = []
    size = 0
    for i in range(12000):
        ext = 'jpg' if i % 6 == 0 else 'txt'
        path = f'mixed/d{i // 100:03}/item{i:05}.{ext}'
        f = p / path
        f.parent.mkdir(parents=True, exist_ok=True)
        count = i % 161 + 1
        f.write_bytes(b'x' * count)
        size += count
        if ext == 'jpg':
            jpg.append(path)
    cases.append(task('Find 2,000 JPGs in 12,000 files', ['ffd', '.jpg', 'mixed'],
                      ['fd', '-H', '-I', '-t', 'f', '-e', 'jpg', '.', 'mixed'],
                      ('\n'.join(jpg) + '\n').encode(), 'sorted-lines'))
    pipe = "find mixed -type f -exec stat -f %z {} + | awk '{s+=$1} END {print s, \"mixed\"}'"
    cases.append(task('Sum logical sizes of 12,000 files', ['fdu', 'mixed'], ['/bin/sh', '-c', pipe],
                      f'{size} mixed\n'.encode(), 'size', label='find+stat+awk'))

    keys = [f'user{i:05}' for i in range(20000)]
    (p / 'nested').write_text(json.dumps([{'user': {'name': key, 'id': i}} for i, key in enumerate(keys)],
                                         separators=(',', ':')))
    args = ['-r', '.[].user.name', 'nested']
    cases.append(task('Extract 20,000 nested names from one array', ['fjq', *args], ['jq', *args],
                      ('\n'.join(keys) + '\n').encode()))
    (p / 'log').write_bytes(b'north 11 21\nsouth 40 20\n' * 500000)
    cases.append(task('Print first field of 1,000,000 rows', ['fawk', '{print $1}', 'log'],
                      ['awk', '{print $1}', 'log'], b'north\nsouth\n' * 500000))
    cases.append(task('Sum third field of 1,000,000 rows', ['fawk', 'sum($3)', 'log'],
                      ['awk', '{s+=$3} END {print s}', 'log'], b'20500000\n'))
    return cases


def normalized(raw, mode):
    if mode == 'sorted-lines':
        if not raw.endswith(b'\n'):
            raise ValueError('missing newline')
        return b'\n'.join(sorted(raw[:-1].split(b'\n'))) + b'\n'
    if mode == 'size':
        # bdu -sb separates the byte count and root name with a tab.
        return raw.replace(b'\t', b' ', 1)
    return raw


def worker():
    plan = json.loads(Path('plan.json').read_text())
    paths = plan['paths']
    for tool, (v, _) in RELEASES.items():
        line = sp.check_output([paths[tool], '--version'], timeout=5).decode().splitlines()[0]
        if line != f'{tool} {v}':
            raise SystemExit(f'Unexpected version {line}')
    for case in plan['cases']:
        samples = {role: [] for role in ROLES}
        argv = {role: [paths[cmd[0]], *cmd[1:]] for role, cmd in case['commands'].items()}
        for i in range(-WARMUPS, plan['rounds']):
            for role in ORDERS[i % len(ORDERS)]:
                start = perf_counter_ns()
                result = sp.run(argv[role], stdout=sp.PIPE, timeout=30)
                elapsed = (perf_counter_ns() - start) / 1e6
                raw = result.stdout
                if result.returncode or digest(normalized(raw, case['normalize'])) != case['expected_sha256']:
                    raise SystemExit(f"{case['name']} / {role}: exit {result.returncode}, "
                                     f"unexpected output {len(raw)} bytes {raw[:120]!r}")
                if i >= 0:
                    samples[role].append(elapsed)
        fire, blood, ref = (median(samples[role]) for role in ROLES)
        print(f"{case['name']} | {fire:.3f} / {blood:.3f} / {ref:.3f} ms | Blood/Fire {blood/fire:.3f}",
              file=sys.stderr, flush=True)
        print(json.dumps(samples), flush=True)


def run(root, args):
    hashes = binaries(root, args.archives)
    cases = canonical(root)
    if not args.core_only:
        cases.extend(extra(root))
    names = ['rg', 'fd', 'jq', 'awk', '/bin/sh', 'stat', 'find', '/bin/bash']
    paths = {tool: str(Path(shutil.which(tool)).resolve()) for tool in names}
    paths.update({p.name: str(p) for p in (root / 'bin').iterdir()})
    versions = {k:v for k,(v,_) in RELEASES.items()}
    for t, flag in [('rg','--version'),('fd','--version'),('jq','--version'),('awk','--version')]:
        versions[t] = sp.check_output([paths[t],flag]).decode().splitlines()[0]
    versions['Fire'] = (ROOT / 'VERSION').read_text().strip()
    plan = dict(cases=cases, paths=paths, rounds=args.rounds)
    rows = sandbox(root, plan, __file__)
    return report(cases, rows, versions, hashes, args.rounds)


def sandbox(root, plan, worker_script):
    py = Path(sys.executable).resolve()
    prefix = Path(sys.base_prefix).resolve()
    # Framework builds (Xcode, Homebrew) hand over to this app. Start it directly.
    app = prefix / 'Resources/Python.app/Contents/MacOS/Python'
    if app.is_file():
        py = app
    (root / 'plan.json').write_text(json.dumps(plan))
    shutil.copyfile(worker_script, root / 'worker.py')
    # Pay sandbox startup once, outside the stopwatch. All commands inherit the
    # same clean environment and read-only access to the same fixtures.
    rules = r'''
(version 1)
(deny default)
(allow file-read* (subpath (param "ROOT")) (subpath (param "PY"))
 (subpath "/System") (subpath "/usr/lib") (subpath "/usr/share")
 (literal "/dev/fd") (literal "/dev/null") (literal "/dev/urandom") (literal "/dev/random")
 (literal "/bin") (literal "/usr/bin") (literal "/usr") (literal "/")
 (literal "/private/etc/localtime") (literal "/private/var/select/sh"))
(allow sysctl-read process-fork)
'''
    # Python's realpath checks each parent of its framework and script.
    # Allow metadata on those exact ancestors, not their contents.
    for parent in set(py.parents) | set(root.parents):
        rules += f'(allow file-read-metadata (literal {json.dumps(str(parent))}))\n'
    for path in [str(py), *plan['paths'].values()]:
        rules += f'(allow file-read* process-exec (literal {json.dumps(path)}))\n'
    # Homebrew ripgrep can link PCRE2 dynamically instead of statically.
    for line in sp.check_output(['/usr/bin/otool', '-L', plan['paths']['rg']], text=True).splitlines()[1:]:
        lib = Path(line.strip().split(' (', 1)[0])
        if lib.is_absolute() and lib.name.startswith('libpcre2-'):
            # dyld reads the Homebrew opt symlink as well as its target.
            for path in {lib, lib.resolve(), *(p for p in lib.parents if p.is_symlink())}:
                rules += f'(allow file-read* (literal {json.dumps(str(path))}))\n'
    (root / 'timing.sb').write_text(rules)
    cmd = ['/usr/bin/sandbox-exec', '-D', f'ROOT={root}', '-D', f'PY={prefix}',
           '-f', 'timing.sb', py, '-I', '-S', '-B', root / 'worker.py', '--worker']
    output = sp.check_output(cmd, cwd=root, stdin=sp.DEVNULL,
                             env=dict(HOME=str(root), PATH='/usr/bin:/bin', LC_ALL='C'))
    return output.decode().splitlines()


def report(cases, rows, versions, hashes, rounds):
    if len(rows) != len(cases):
        raise SystemExit('Incomplete timing record')
    for case, row in zip(cases, rows):
        case['samples_ms'] = values = json.loads(row)
        case['medians_ms'] = med = {k:median(v) for k,v in values.items()}
        case['blood_over_fire'] = med['blood']/med['fire']
        case['reference_over_fire'] = med['reference']/med['fire']
        for command in case['commands'].values():
            if len(command)>100:
                command[-2530:] = ['<2,530 generated source paths in creation order>']
        if case['fire'] == 'ffd' and case['group'] == 'Extra':
            case['note'] = 'Literal .jpg and extension filters select the same files on this tree.'
        if case['fire'] == 'fdu':
            case['note'] = 'Logical bytes in regular files. The reference is a three-command pipeline.'
        if case['normalize'] == 'sorted-lines' and case['fire'] == 'fgrep':
            case['note'] = 'Same explicit paths for all three tools. No directory traversal.'
    return dict(python=platform.python_version(), fixture_source='bench/tools.py',
                runner_sha256=digest(Path(__file__).read_bytes()),
                fixture_sha256=digest(Path(__file__).with_name('tools.py').read_bytes()),
                chip=sp.check_output(['sysctl','-n','machdep.cpu.brand_string']).decode().strip(),
                os='macOS '+platform.mac_ver()[0],utc=datetime.now(timezone.utc).isoformat(),
                versions=versions,rounds=rounds,warmups=WARMUPS,orders=ORDERS,cases=cases,
                binary_sha256=hashes,archive_sha256={k:v[1] for k,v in RELEASES.items()},
                timing='Wall time including startup and pipe capture. Every output checked outside timing.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archives', type=Path, help='Use a directory of pinned tarballs instead of downloading.')
    parser.add_argument('--rounds', type=int, default=30, help='A positive multiple of six.')
    parser.add_argument('--core-only', action='store_true')
    parser.add_argument('--out', type=Path, default=ROOT/'dist/bench/Fire-vs-Blood.json')
    parser.add_argument('--allow-retired-synthetic', action='store_true',
                        help='Required. This harness is retired (tab rewriting, asymmetric flags, synthetic fixtures).')
    args = parser.parse_args()
    if not args.allow_retired_synthetic:
        parser.error('retired synthetic harness; pass --allow-retired-synthetic to run anyway '
                     '(do not cite results; use bench/dropin/ instead)')
    if args.rounds < 6 or args.rounds % 6:
        parser.error('use a positive multiple of six for balanced ordering')
    if (platform.system(),platform.machine()) != ('Darwin','arm64'):
        parser.error('requires Apple Silicon macOS')
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='timing.') as temp:
        data = run(Path(temp).resolve(), args)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, indent=2)+'\n')
    print(args.out)


if __name__ == '__main__':
    if sys.argv[1:] == ['--worker']:
        worker()
    else:
        main()
