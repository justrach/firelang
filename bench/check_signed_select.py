#!/usr/bin/env python3
"""--system if-less-then-0-else must clamp, not keep the wrapped word.

The Darwin cross-link also requires llvm-mc, ld.lld and llvm-readelf on PATH.
"""
from pathlib import Path
import platform
import runpy
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build' / 'firec'

SRC = r'''
partial def less(a: u64, b: u64) : bool :=
  a + 9223372036854775808 < b + 9223372036854775808

partial def clamp(v: u64) : u64 :=
  if less(v, 0) then 0 else v

partial def kadane(best: u64, i: u64, s: u64, n: u64, v: u64) : u64 :=
  if i >= n then best else
  let x := v + (rtByte(s + i) - 53);
  let y := clamp(x);
  let b := if less(best, y) then y else best;
  kadane(b, i + 1, s, n, y)

partial def digits(p: u64, n: u64) : u64 :=
  let end := if n < 10 then p else digits(p, n / 10);
  let c := rtSetByte(end, n % 10 + 48);
  end + 1

partial def main(argc: u64, argv: u64) : u64 :=
  if argc < 2 then 2 else
  let s := rtLoad(argv + 8);
  let n := kadane(0, 0, s, sys_strlen(s), 0);
  let buf := sys_calloc(1, 32);
  let end := digits(buf, n);
  let nl := rtSetByte(end, 10);
  let w := sys_write(1, buf, end + 1 - buf);
  0
'''


def check_darwin(tmp, exe):
    deps = sp.check_output(['otool', '-L', exe], text=True, timeout=10)
    libraries = [line.split()[0] for line in deps.splitlines()[1:] if line.strip()]
    if libraries != ['/usr/lib/libSystem.B.dylib']:
        raise SystemExit(f'unexpected Mach-O dependencies:\n{deps}')

    # Mach-O has no DT_NEEDED. Cross-link the same program with Fire's Linux
    # syscall runtime to retain the static ELF check on macOS as well.
    obj, runtime, elf = tmp / 'linux.o', tmp / 'runtime.o', tmp / 'linux'
    obj.write_bytes(sp.check_output([FIREC, '--linux-x64', '--system'], input=SRC.encode(), timeout=30))
    gas = runpy.run_path(str(ROOT / 'bootstrap/linux_rt.py'))['GAS']
    sp.run(['llvm-mc', '-triple=x86_64-linux-gnu', '-filetype=obj', '-o', runtime],
           input=gas, text=True, check=True, timeout=30)
    sp.check_call(['ld.lld', '-nostdlib', '-static', '-e', '_start', '-z', 'noexecstack',
                   '-z', 'separate-code', '--gc-sections', '--build-id=none', obj, runtime, '-o', elf], timeout=30)
    headers = sp.check_output(['llvm-readelf', '-l', elf], text=True, timeout=10)
    if 'INTERP' in headers or 'DYNAMIC' in headers:
        raise SystemExit(f'unexpected dynamic ELF segment:\n{headers}')
    sections = sp.check_output(['llvm-readelf', '-S', elf], text=True, timeout=10)
    if '.rodata' in sections:
        raise SystemExit(f'unused printf/.rodata.nullstr was not garbage-collected:\n{sections}')
    return sp.check_output(['llvm-readelf', '-d', elf], text=True, timeout=10)


def main():
    if not FIREC.is_file():
        print('SKIP: no .fire-build/firec')
        return 0
    with tempfile.TemporaryDirectory(prefix='fire-signed-') as scratch:
        tmp = Path(scratch)
        obj = tmp / 't.o'
        obj.write_bytes(sp.check_output([str(FIREC), '--system'], input=SRC.encode(), timeout=30))
        exe = tmp / 't'
        sp.check_call(['/bin/sh', str(ROOT / 'bootstrap/link.sh'), 'program', str(obj), str(exe)], timeout=30)
        out = sp.check_output([str(exe), '7561091391301459991938956256017591318168'], timeout=10)
        if out != b'18\n':
            raise SystemExit(f'expected 18, got {out!r}')
        if sys.platform == 'darwin':
            needed = check_darwin(tmp, exe)
        elif platform.machine() == 'x86_64':
            needed = sp.check_output(['readelf', '-d', str(exe)], text=True)
        else:  # only x64 Linux has a runtime without a C library
            print('PASS: signed select clamp')
            return 0
        if 'Shared library' in needed or 'NEEDED' in needed:
            raise SystemExit(f'static ELF still has NEEDED:\n{needed}')
    print('PASS: signed select clamp + static syscall ELF')
    return 0


if __name__ == '__main__':
    sys.exit(main())
