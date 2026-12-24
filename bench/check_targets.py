#!/usr/bin/env python3
"""Every Fire program in this repository compiles for all six targets, or is refused for a known reason.

A program that only one processor or system refuses is easy to miss: the other checks compile what they
run. The examples whose results do not depend on files or time also run, on this machine with and without
--reference and, with --arm64, on the Linux ARM64 backend under qemu-aarch64; all must print the same.
"""
import argparse
import concurrent.futures
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
TARGETS = ['linux-x64', 'macos-x64', 'windows-x64', 'linux-arm64', 'windows-arm64', 'macos-arm64']
REFUSED = ('disk and lock services require POSIX', 'Files operations require', 'tool evaluations require', 'map evaluations require',
           'Metal services require macOS', 'this service requires macOS or Linux')
KNOWN = {('bench/hbench/18_mt_raytrace.fire', 'windows-x64'): 'more than 4080 bytes of stack'}
NOT_RUN = {'files', 'crash_recovery', 'stdin', 'lines'}       # they work on files or read input
STD = b'\n#std\n' + (ROOT / 'std/std.fire').read_bytes()         # firec puts the library behind each program


def compiled(source, *mode):
    return subprocess.run([FIREC, *mode], input=source, capture_output=True, timeout=300)


def compile_all(path):
    """What went wrong with one program, as lines."""
    plain, name, first = path.read_bytes(), path.relative_to(ROOT).as_posix(), {}
    for target in TARGETS:
        r = compiled(plain + STD, '--' + target)
        if r.returncode == 1 and compiled(plain, '--' + target, '--system').returncode == 0:
            continue
        if r.returncode:
            first[target] = r.stderr.decode(errors='replace').strip()[:200] if r.returncode > 0 else f'the compiler crashed ({r.returncode})'
    if len(first) == len(TARGETS) and len(set(first.values())) == 1 and 'crashed' not in first[TARGETS[0]] and 'invalid arena' not in first[TARGETS[0]]:
        return None                                 # no program by itself, or one that must be refused
    return [f'{name} for {t}: {e}' for t, e in first.items() if not any(x in e for x in REFUSED) and KNOWN.get((name, t), '\n') not in e]


def output(source, tmp, *mode):
    obj, exe = tmp / 'p.o', tmp / 'p'
    r = compiled(source, *mode)
    assert r.returncode == 0, r.stderr.decode()
    obj.write_bytes(r.stdout)
    if '--linux-arm64' in mode and platform.machine() != 'aarch64':
        link = subprocess.run(['aarch64-linux-gnu-gcc', '-static', obj, *(ROOT / f'runtime/{c}.c' for c in ('os', 'heap', 'float')), '-lm', '-lpthread', '-o', exe], capture_output=True, text=True)
        if 'undefined reference' in link.stderr:
            return None                             # GMP and the C library of an example are there for this machine only
        assert link.returncode == 0, link.stderr
        return subprocess.run(['qemu-aarch64', exe], capture_output=True, timeout=60)
    subprocess.run(['sh', ROOT / 'bootstrap/link.sh', 'program', obj, exe], check=True, capture_output=True)
    return subprocess.run([exe], capture_output=True, timeout=60)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--arm64', action='store_true')
    arm64 = ap.parse_args().arm64
    files = sorted(p for d in ('bench', 'examples', 'tests') for p in (ROOT / d).rglob('*.fire') if 'results' not in p.parts)
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        found = list(pool.map(compile_all, files))
    bad = [line for lines in found if lines for line in lines]
    print(*bad, sep='\n', end='\n' * bool(bad))
    if bad:
        sys.exit(f'{len(bad)} programs do not compile for a target')
    ran = 0
    with tempfile.TemporaryDirectory(prefix='fire-targets-') as d:
        for path in sorted((ROOT / 'examples').glob('*.fire')):
            source = path.read_bytes() + STD
            if path.stem in NOT_RUN or compiled(source).returncode:
                continue
            want = output(source, Path(d), '--reference')
            for mode in [[]] + [['--linux-arm64']] * arm64:
                got = output(source, Path(d), *mode)
                if got and (got.stdout, got.returncode) != (want.stdout, want.returncode):
                    sys.exit(f'{path.name} {" ".join(mode)}: printed {got.stdout!r}, with --reference {want.stdout!r}')
            ran += 1
    print(f'{sum(x is not None for x in found)} programs compile for all six targets, or miss one for a known reason, {sum(x is None for x in found)} are refused by all, {ran} examples print the same as with --reference')


if __name__ == '__main__':
    main()
