"""Check the same five Fire programs with two native compiler/runtime pairs.

Never mix the historical Stat layout and the current OS shim. Run the
current reference suites on both sets of audited binaries before making
either available to bench_normalized.py. No timing takes place here.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / 'hbench'))
import compiler_pair as pair

TOOLS = ('fdu', 'ffd', 'fgrep', 'fjq', 'fawk')


def inputs(tree):
    files = ['.fire-build/firec', 'firec', 'bootstrap/link.sh', 'bootstrap/linux_rt.py']
    files += [f'runtime/{name}.{ext}' for name in ('os', 'heap', 'float') for ext in ('c', 'h')]
    if (tree / 'std/std.fire').is_file():
        files.append('std/std.fire')
    return {file: pair.digest(tree / file) for file in files}


def native(binary):
    if platform.system() == 'Darwin':
        pair.output('lipo', '-verify_arch', platform.machine(), binary)
    else:
        header = pair.output('readelf', '-h', binary)
        arch = 'X86-64' if platform.machine() == 'x86_64' else 'AArch64'
        if not any('Machine:' in line and arch in line for line in header.splitlines()):
            raise SystemExit(f'{binary} is not a native {arch} executable')


def check(tree, role, src, work, out):
    # The driver resolves the linker and runtime relative to its own tree.
    # Large historical programs take longer than hbench's proof timeout.
    dest = work / role
    dest.mkdir(exist_ok=True)
    binary, trust = pair.build(tree / 'firec', src, dest=dest, timeout=1800)
    native(binary)
    suite = HERE / f'test_{src.stem}.py'
    suite_hash = pair.digest(suite)
    log = out / f'{role}-{src.stem}.log'
    with log.open('wb') as f:
        result = subprocess.run([sys.executable, '-B', '-u', suite, binary], cwd=ROOT,
                                stdout=f, stderr=subprocess.STDOUT)
    if pair.digest(suite) != suite_hash:
        raise SystemExit(f'{suite} changed during the reference checks')
    return {'trust': trust, 'suite_sha256': suite_hash,
            'exit': result.returncode, 'log': log.name, 'log_sha256': pair.digest(log)}


def compare(trees, sources, names, out):
    # fdu and fawk import test_fgrep. The stdin helper is shared too.
    def suite_inputs():
        files = ['pipe_run.py', *(f'test_{t}.py' for t in TOOLS)]
        return {file: pair.digest(HERE / file) for file in files}

    report = {'qualified': False, 'system': platform.system(), 'machine': platform.machine(),
              'suite_inputs': suite_inputs(),
              'inputs': {role: inputs(tree) for role, tree in trees.items()}, 'tools': {}}
    if len({files['.fire-build/firec'] for files in report['inputs'].values()}) != 2:
        raise SystemExit('same compiler binary on both sides')
    out.mkdir(parents=True)
    manifest = out / 'report.json'

    def save():
        manifest.write_text(json.dumps(report, indent=2) + '\n')

    with tempfile.TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        for name in names:
            src = work / f'{name}.fire'
            shutil.copyfile(sources / src.name, src)
            row = report['tools'][name] = {'source_sha256': pair.digest(src)}
            for role, tree in trees.items():
                print(f'{role} {name}: checking', flush=True)
                try:
                    row[role] = check(tree, role, src, work, out)
                except (SystemExit, subprocess.TimeoutExpired, OSError) as exc:
                    row[role] = {'error': str(exc)}
                    print(f'{role} {name}: {exc}', file=sys.stderr)
                else:
                    if row[role]['exit']:
                        print(f'{role} {name}: failed, see {out / row[role]["log"]}', file=sys.stderr)
                save()
                if suite_inputs() != report['suite_inputs']:
                    raise SystemExit('reference suite or shared helper changed during checks')
                if pair.digest(src) != row['source_sha256']:
                    raise SystemExit(f'{name} changed during checks')
        if any(row[role].get('exit') != 0 for row in report['tools'].values() for role in trees):
            raise SystemExit('comparison rejected, see ' + str(manifest))
        for name, row in report['tools'].items():
            if len({row[role]['suite_sha256'] for role in trees}) != 1:
                raise SystemExit(f'different reference suites for {name}')
        for role, tree in trees.items():
            if inputs(tree) != report['inputs'][role]:
                raise SystemExit(f'{role} compiler or runtime changed during checks')
            for name in names:
                expected = report['tools'][name][role]['trust']['release']['sha256']
                if pair.digest(work / role / name) != expected:
                    raise SystemExit(f'{role} {name} changed after testing')
        for role in trees:
            (out / role).mkdir()
            for name in names:
                (work / role / name).rename(out / role / name)
        report['qualified'] = True
        save()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline-tree', required=True, type=Path, help='seeded historical checkout')
    p.add_argument('--source-dir', type=Path, help='common Fire sources, default to baseline examples/tools/pure')
    p.add_argument('--only', action='append', choices=TOOLS)
    p.add_argument('--out', required=True, type=Path, help='new directory for reports and passing binaries')
    a = p.parse_args()
    if platform.system() not in ('Darwin', 'Linux') or platform.machine() not in ('arm64', 'aarch64', 'x86_64'):
        p.error('requires native ARM64 or x86-64 on macOS or Linux')
    if platform.system() == 'Darwin' and pair.output('sysctl', '-in', 'sysctl.proc_translated').strip() == '1':
        p.error('use a native interpreter on Apple Silicon')
    baseline = a.baseline_tree.resolve()
    for tree in (ROOT, baseline):
        if not (tree / '.fire-build/firec').is_file():
            p.error(f'run sh bootstrap/build.sh --seed in {tree}')
        native(tree / '.fire-build/firec')
    if a.out.exists():
        p.error('--out must be a new directory')
    sources = a.source_dir or baseline / 'examples/tools/pure'
    compare({'current': ROOT, 'baseline': baseline}, sources, tuple(dict.fromkeys(a.only or TOOLS)), a.out.resolve())


if __name__ == '__main__':
    main()
