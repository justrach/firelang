#!/usr/bin/env python3
"""Programs that a compiler of Fire accepted and compiled wrongly, with the values they should print.

bench/miscompiled/*.fire hold one program each; `-- expect:` has the values. Each runs as it is and behind one and three functions
that nothing calls: they move its syntax tree, and generated code must not depend on where that sits. The targets are the ones
that run here: linux-x64, linux-x64-v3 (with AVX2) and linux-arm64 (with aarch64-linux-gnu-gcc and qemu-aarch64-static) or
macos-arm64. --mutations brings back rules that made some of them wrong and expects a wrong value.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bench'))
from check_byte_masks import mutant  # noqa: E402

FIREC = ROOT / '.fire-build/firec'
PROGRAMS = ROOT / 'bench/miscompiled'
RUNTIME = [ROOT / 'runtime' / f'{name}.c' for name in ('os', 'heap', 'float')]
UNUSED = 'partial def unused{0}(a: u64, b: u64) : u64 := if a = 0 then b else unused{0}(Bit.sub(a, 1), Bit.add(b, {0}))\n'

# file, text, the rule that was wrong, target, program that shows it
MUTATIONS = [
    ('xloop.fire', 'if v=32||sv9=1&&v=9 then xlIB', 'if v=32 then xlIB', 'linux-x64', 'answer_in_a_saved_register'),
    ('loop.fire', 'if!lVp(v)then v', 'if v!=32 then v', 'linux-arm64', 'product_name'),
    ('loop.fire', 'let k:=lKl(e);if k!=0 then k else lBn(e,r)', 'let k:=if cell(e)=13&&a5(cell(e+3))=8&&cell(cell(e+2))=11&&a5(cell(cell(e+2)+3))=8&&'
     'cell(195)!=0&&cell(cell(cell(e+2)+2))=81 then(let s:=emit(3506438144+8192+cell(196)*32+r);let l:=emit(3544251392+262144+64512+r*33);r)else 0;'
     'if k!=0 then k else lBn(e,r)', 'linux-arm64', 'shift_of_kept_length'),
    ('neon.fire', 'let s:=emit(1314968576+(if x then t*65536+a*32 else a*65536+t*32)+t)', 'let s:=emit(1314966528+1048576+a*32+t)',
     'linux-arm64', 'axpy_rounds_once'),
    ('neon.fire', 'nbAxpy(0,M/32%2=1,M>63)', 'nbAxpy(0,M/32%2=0,M>63)', 'linux-arm64', 'axpy_keeps_the_left_nan'),
    ('neon.fire', 'nbAxpy(0,M/32%2=1,M>63)', 'nbAxpy(0,M/32%2=1,false)', 'linux-arm64', 'axpy_keeps_the_left_nan'),
]


def targets():
    """Target, C compiler and what runs its programs."""
    machine = {'x86_64': 'x64', 'amd64': 'x64', 'aarch64': 'arm64', 'arm64': 'arm64'}[platform.machine().lower()]
    if sys.platform == 'darwin':
        return [('macos-arm64', ['cc'], [])] if machine == 'arm64' else []
    found = [(f'linux-{machine}', ['gcc'], [])]
    if machine == 'x64' and ' avx2 ' in Path('/proc/cpuinfo').read_text():
        found.append(('linux-x64-v3', ['gcc'], []))
    if machine == 'x64' and shutil.which('aarch64-linux-gnu-gcc') and shutil.which('qemu-aarch64-static'):
        found.append(('linux-arm64', ['aarch64-linux-gnu-gcc', '-static'], ['qemu-aarch64-static']))
    return found


def run(firec, target, path, unused):
    """What the program prints, or why it prints nothing. None: it needs GMP."""
    name, cc, prefix = target
    with tempfile.TemporaryDirectory(prefix='fire-miscompiled-') as work:
        obj, out = Path(work) / 'main.o', Path(work) / 'main'
        for _ in range(3):  # a proof can end inconclusively on a busy machine
            r = subprocess.run([firec, f'--{name}'], input=(''.join(UNUSED.format(i) for i in range(unused)) + path.read_text()).encode(), capture_output=True)
            if b'inconclusive' not in r.stderr:
                break
        if r.returncode or not r.stdout:
            return f'rejected: {r.stderr.decode()[-200:].strip()}'
        if b'__gmpz_' in r.stdout:
            return None
        obj.write_bytes(r.stdout)
        subprocess.run([*cc, obj, *RUNTIME, '-lm', '-pthread', '-o', out], check=True)
        try:
            r = subprocess.run([*prefix, out], capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return 'does not end'
        return f'exit status {r.returncode}' if r.returncode else ' '.join(l.rsplit(' = ', 1)[-1] for l in r.stdout.splitlines() if l.strip())


def expected(path):
    return next(l for l in path.read_text().splitlines() if l.startswith('-- expect: '))[11:]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--firec', type=Path, default=FIREC)
    parser.add_argument('--programs', type=Path, default=PROGRAMS, help='a folder with programs')
    parser.add_argument('--mutations', action='store_true', help='also check that broken rules are caught')
    parser.add_argument('--jobs', type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = parser.parse_args()
    here = targets()
    files = sorted(args.programs.glob('*.fire'))
    assert files, 'no programs'
    jobs = [(target, path, unused) for path in files for target in here for unused in (0, 1, 3)]
    wrong, skipped = 0, set()
    with ThreadPoolExecutor(args.jobs) as pool:
        for (target, path, unused), got in zip(jobs, pool.map(lambda job: run(args.firec.resolve(), *job), jobs)):
            if got is None:
                skipped.add(path.stem)
            elif got != expected(path):
                wrong += 1
                print(f'{path.stem} on {target[0]}{f" behind {unused} functions" * bool(unused)}: {got} instead of {expected(path)}', flush=True)
    assert not wrong, f'{wrong} of {len(jobs)} runs are wrong'
    if args.mutations:
        sources = {p.name: p.read_text() for p in sorted((ROOT / 'bootstrap').glob('*.fire'))}
        for file, old, new, name, program in MUTATIONS:
            target = next((t for t in here if t[0] == name), None)
            if target is None:
                print(f'not run: {file} {old[:50]!r} needs {name}')
                continue
            with tempfile.TemporaryDirectory(prefix='fire-miscompiled-') as work:
                path = PROGRAMS / f'{program}.fire'
                got = run(mutant(args.firec.resolve(), Path(work), sources, file, old, new), target, path, 0)
                assert got != expected(path) and not got.startswith('rejected'), f'NOT CAUGHT: {file}: {new[:80]!r}: {got}'
                print(f'CAUGHT {file} {new[:60]!r}: {program}', flush=True)
    print(f'PASS: {len(files) - len(skipped)} programs on {", ".join(t[0] for t in here)}'
          + (f'; not run, they need GMP: {", ".join(sorted(skipped))}' if skipped else ''))


if __name__ == '__main__':
    main()
