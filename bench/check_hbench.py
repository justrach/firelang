#!/usr/bin/env python3
"""RESULT= parity: Fire vs clang -O3 on the five hbench kernels."""
from pathlib import Path
import os
import platform
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '.fire-build' / 'hbench'
BENCHES = (
    '01_sieve',
    '02_nbody',
    '03_matmul',
    '04_mandelbrot',
    '05_quicksort',
)
# Unallocated 1-source FP encoding previously emitted for FSQRT in loopFloatD.
BAD_FSQRT = 0x1E62C000
GOOD_FSQRT = 0x1E61C000  # fsqrt d0, d0
# ldr Xt, [Xn, Xm, lsl #3]  (option=LSL, S=1 on 64-bit)
LDR_X_LSL3 = 0xF8607800
LDR_X_LSL3_MASK = 0xFFE0FC00
# fmov dN, #4.0
FMOV_D_4 = 0x1E621000
FMOV_D_4_MASK = 0xFFFFFFE0
# sub Xd, Xn, Xm, lsl #3  (56 = 64-8)
SUB_LSL3 = 0xCB000C00
SUB_LSL3_MASK = 0xFFE0FC00


def fire_bin() -> Path:
    for name in ('fire', 'firec'):
        p = ROOT / name
        if p.exists():
            return p
    raise AssertionError('no ./fire or ./firec in the checkout root')


def cc_bin() -> str:
    return 'clang' if platform.system() == 'Darwin' else os.environ.get('CC', 'cc')


def c_src(name: str) -> Path:
    nested = ROOT / 'bench' / 'hbench' / 'c' / f'{name}.c'
    if nested.exists():
        return nested
    top = ROOT / 'bench' / 'hbench' / f'{name}.c'
    if top.exists():
        return top
    raise AssertionError(f'missing C source for {name}')


def check_call(cmd, what):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(f'{what} failed ({r.returncode}):\n{r.stderr}\n{r.stdout}')
    return r


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    firec = fire_bin()
    cc = cc_bin()
    for name in BENCHES:
        src = ROOT / 'bench' / 'hbench' / f'{name}.fire'
        exe = OUT / name
        check_call([str(firec), 'build', '--release', str(src), '-o', str(exe)], f'fire {name}')
        csrc = c_src(name)
        cexe = OUT / f'{name}_c'
        check_call([cc, '-O3', '-o', str(cexe), str(csrc), '-lm'], f'{cc} {name}')
        fr = subprocess.run([str(exe)], capture_output=True, text=True, timeout=180)
        cr = subprocess.run([str(cexe)], capture_output=True, text=True, timeout=180)
        fo, co = fr.stdout.strip(), cr.stdout.strip()
        if fr.returncode != 0 or cr.returncode != 0:
            raise AssertionError(
                f'{name} rc Fire={fr.returncode} C={cr.returncode}\nFire {fo!r}\nC {co!r}')
        if fo != co or not fo.startswith('RESULT='):
            raise AssertionError(f'{name} RESULT mismatch\nFire {fo!r}\nC {co!r}')
        print(f'{name}: {fo}')

    nbody = (OUT / '02_nbody').read_bytes()
    words = struct.unpack('<%dI' % (len(nbody) // 4), nbody[:len(nbody) // 4 * 4])
    if BAD_FSQRT in words:
        raise AssertionError('02_nbody contains illegal FSQRT encoding 0x1E62C000')
    if platform.machine() == 'arm64':
        if not any((w & 0xFFFFFC00) == GOOD_FSQRT for w in words):
            raise AssertionError('02_nbody missing FSQRT d0,d0 encoding 0x1E61C000')
        if not any((w & SUB_LSL3_MASK) == SUB_LSL3 for w in words):
            raise AssertionError('02_nbody missing sub xN, xN, xN, lsl #3 for *56')
        qs = (OUT / '05_quicksort').read_bytes()
        qw = struct.unpack('<%dI' % (len(qs) // 4), qs[:len(qs) // 4 * 4])
        if not any((w & LDR_X_LSL3_MASK) == LDR_X_LSL3 for w in qw):
            raise AssertionError('05_quicksort missing ldr xN, [xN, xN, lsl #3]')
        mandel = (OUT / '04_mandelbrot').read_bytes()
        mw = struct.unpack('<%dI' % (len(mandel) // 4), mandel[:len(mandel) // 4 * 4])
        if not any((w & FMOV_D_4_MASK) == FMOV_D_4 for w in mw):
            raise AssertionError('04_mandelbrot missing fmov dN, #4.0')
    print('hbench RESULT= parity OK')


if __name__ == '__main__':
    try:
        main()
    except AssertionError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
