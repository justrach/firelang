#!/usr/bin/env python3
"""RESULT= parity: Fire vs C -O3 on the five hbench kernels. Per-run timeout."""
from pathlib import Path
import os
import platform
import shutil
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
TIMEOUT = {
    '01_sieve': 60,
    '02_nbody': 180,
    '03_matmul': 120,
    '04_mandelbrot': 180,
    '05_quicksort': 90,
}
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
# ldr Xt, [Xn, #imm] unsigned (imm12>=32 → offset>=256, beyond signed 9-bit)
LDR_X_UOFF = 0xF9400000
LDR_X_UOFF_MASK = 0xFFC00000
# csel Xd, xzr, Xm, eq  (if x=0 then 0 else x-1)
CSEL_XZR_EQ = 0x9A8003E0
CSEL_XZR_EQ_MASK = 0xFFE00FE0
# cmp Xn, Xm, lsr #3  (i > (len-8)/8 ≡ i >= len>>3)
CMP_LSR3 = 0xEB400C1F
CMP_LSR3_MASK = 0xFFE0FC1F
# fcmp d0, d15  (hoisted f64 compare immediate)
FCMP_D0_D15 = 0x1E6F2000


def fire_cmd():
    if os.name == 'nt':
        return [str(ROOT / 'firec.cmd')]
    cli = ROOT / 'firec'
    if cli.is_file():
        return [str(cli)]
    fire = ROOT / 'fire'
    if fire.is_file():
        return [str(fire)]
    raise AssertionError('no ./fire, ./firec, or ./firec.cmd in the checkout root')


def zig_cc():
    zig = shutil.which('zig')
    if zig:
        return zig
    for cand in (
        Path(r'C:\Users\Docker\tools\zig-x86_64-windows-0.17.1\zig.exe'),
        Path(r'C:\Users\Docker\tools\fire-tools\ziglang\zig.exe'),
    ):
        if cand.is_file():
            return str(cand)
    return None


def c_src(name: str) -> Path:
    nested = ROOT / 'bench' / 'hbench' / 'c' / f'{name}.c'
    if nested.exists():
        return nested
    top = ROOT / 'bench' / 'hbench' / f'{name}.c'
    if top.exists():
        return top
    raise AssertionError(f'missing C source for {name}')


def compile_c(name: str, cexe: Path) -> None:
    csrc = c_src(name)
    zig = zig_cc() if os.name == 'nt' else None
    if zig:
        cc = [zig, 'cc', '-O3', '-ffp-contract=off', str(csrc), '-o', str(cexe)]
        if name.startswith('02_'):
            cc.insert(-2, '-lm')
    else:
        if platform.system() == 'Darwin':
            cc_bin = os.environ.get('CC') or shutil.which('clang') or 'clang'
        else:
            cc_bin = os.environ.get('CC') or shutil.which('clang') or shutil.which('gcc') or 'cc'
        cc = [cc_bin, '-std=c11', '-O3', str(csrc), '-o', str(cexe)]
        if name.startswith('02_'):
            cc.append('-lm')
    check_call(cc, f'c {name}')


def check_call(cmd, what, cwd=None):
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if r.returncode != 0:
        raise AssertionError(f'{what} failed ({r.returncode}):\n{r.stderr}\n{r.stdout}')
    return r


# Nested `if FormB then 999 else if a[i]<10 then walk(i+1) else i`.
# Invert must jmp to 999, not fall through to `else i`, when i+1 > bound.
FORMB_INVERT_SRC = r'''
partial def wr(s: Bytes) : u64 uses [Io] :=
  try Io.write(Io.stdout, s)
  catch Io.Denied then 0
  catch Io.Invalid then 0
  catch Io.Failure then 0

-- 8 params so x64 pins FormB in r13 (cell 236=13), matching qs.
-- mode=0 else is a self-tail so thenAt binds at the FormB cmp (a&&b path),
-- not at the skip-else trampoline. Nested else `i` != FAIL_EXPR `999`.
partial def walk(a: MutBytes, st: MutBytes, sp: u64, lo: u64, hi: u64, i: u64, j: u64, mode: u64) : u64 :=
  if byteLen(a) < 8 || byteLen(st) < 8 then 999 else
  if mode = 0 then
    if i > (byteLen(a) - 8) / 8 then 999 else
    let off := i * 8;
    if off > byteLen(a) - 8 then 999 else
    if byteGet64(a, off) < 10 then
      walk(a, st, sp, lo, hi, Bit.add(i, 1), j, 0)
    else i
  else
    if mode = 1 then 0 else walk(a, st, sp, lo, hi, i, j, 1)

partial def go(a: MutBytes, st: MutBytes) : u64
  requires byteLen(a) >= 16 && byteLen(st) >= 8
:=
  let w0 := byteSet64(a, 0, 1);
  let w1 := byteSet64(a, 8, 2);
  let r0 := walk(a, st, 0, 0, 0, 0, 0, 0);
  let r1 := walk(a, st, 0, 0, 0, 2, 0, 0);
  if r0 = 999 && r1 = 999 then 999 else 0

partial def main() : u64 uses [Io] :=
  let b := byteBuf(16);
  let st := byteBuf(16);
  let r := go(byteBufMutBytes(b), byteBufMutBytes(st));
  let s := if r = 999 then lit("RESULT=999\n") else lit("RESULT=FAIL\n");
  let w := wr(s);
  let d0 := byteBufDrop(b);
  let d1 := byteBufDrop(st);
  0
'''


def check_formb_invert_fail_expr() -> None:
    import tempfile
    with tempfile.TemporaryDirectory(prefix='fire-formb-') as scratch:
        src = Path(scratch) / 'formb_invert.fire'
        exe = Path(scratch) / ('formb_invert.exe' if os.name == 'nt' else 'formb_invert')
        src.write_text(FORMB_INVERT_SRC)
        check_call(fire_cmd() + ['build', '--release', str(src), '-o', str(exe)],
                   'fire formb_invert', cwd=ROOT)
        r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        out = next((ln.strip() for ln in r.stdout.splitlines() if ln.startswith('RESULT=')), '')
        if r.returncode != 0 or out != 'RESULT=999':
            raise AssertionError(
                f'formb invert FAIL_EXPR: rc={r.returncode} {out!r}\n{r.stdout!r}\n{r.stderr!r}')
        print(f'formb_invert: {out}')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    ext = '.exe' if os.name == 'nt' else ''
    fire_exes = {}
    for name in BENCHES:
        src = ROOT / 'bench' / 'hbench' / f'{name}.fire'
        exe = OUT / f'{name}_fire{ext}'
        check_call(fire_cmd() + ['build', '--release', str(src), '-o', str(exe)], f'fire {name}', cwd=ROOT)
        fire_exes[name] = exe
        cexe = OUT / f'{name}_c{ext}'
        compile_c(name, cexe)
        fr = subprocess.run([str(exe)], capture_output=True, text=True, timeout=TIMEOUT[name])
        cr = subprocess.run([str(cexe)], capture_output=True, text=True, timeout=TIMEOUT[name])
        fo = next((ln.strip() for ln in fr.stdout.splitlines() if ln.startswith('RESULT=')), '')
        co = next((ln.strip() for ln in cr.stdout.splitlines() if ln.startswith('RESULT=')), '')
        if fr.returncode != 0 or cr.returncode != 0:
            raise AssertionError(
                f'{name} rc Fire={fr.returncode} C={cr.returncode}\nFire {fr.stdout!r}\nC {cr.stdout!r}')
        if fo != co or not fo.startswith('RESULT='):
            raise AssertionError(f'{name} RESULT mismatch\nFire {fo!r}\nC {co!r}')
        print(f'{name}: {fo}')

    nbody = fire_exes['02_nbody'].read_bytes()
    words = struct.unpack('<%dI' % (len(nbody) // 4), nbody[:len(nbody) // 4 * 4])
    if BAD_FSQRT in words:
        raise AssertionError('02_nbody contains illegal FSQRT encoding 0x1E62C000')
    if platform.system() == 'Darwin' and platform.machine() == 'arm64':
        if not any((w & 0xFFFFFC00) == GOOD_FSQRT for w in words):
            raise AssertionError('02_nbody missing FSQRT d0,d0 encoding 0x1E61C000')
        if not any((w & SUB_LSL3_MASK) == SUB_LSL3 for w in words):
            raise AssertionError('02_nbody missing sub xN, xN, xN, lsl #3 for *56')
        qs = fire_exes['05_quicksort'].read_bytes()
        qw = struct.unpack('<%dI' % (len(qs) // 4), qs[:len(qs) // 4 * 4])
        if not any((w & LDR_X_LSL3_MASK) == LDR_X_LSL3 for w in qw):
            raise AssertionError('05_quicksort missing ldr xN, [xN, xN, lsl #3]')
        if not any((w & LDR_X_UOFF_MASK) == LDR_X_UOFF and ((w >> 10) & 0xFFF) >= 32 for w in qw):
            raise AssertionError('05_quicksort missing unsigned ldr xN, [xN, #imm>=256]')
        if not any((w & CSEL_XZR_EQ_MASK) == CSEL_XZR_EQ for w in qw):
            raise AssertionError('05_quicksort missing csel xN, xzr, xN, eq')
        if not any((w & CMP_LSR3_MASK) == CMP_LSR3 for w in qw):
            raise AssertionError('05_quicksort missing cmp xN, xN, lsr #3')
        mandel = fire_exes['04_mandelbrot'].read_bytes()
        mw = struct.unpack('<%dI' % (len(mandel) // 4), mandel[:len(mandel) // 4 * 4])
        if not any((w & FMOV_D_4_MASK) == FMOV_D_4 for w in mw):
            raise AssertionError('04_mandelbrot missing fmov dN, #4.0')
        if FCMP_D0_D15 not in mw:
            raise AssertionError('04_mandelbrot missing fcmp d0, d15 for hoisted 4.0')
    check_formb_invert_fail_expr()
    print('hbench RESULT= parity OK')


if __name__ == '__main__':
    try:
        main()
    except subprocess.TimeoutExpired as e:
        print(f'timed out: {e}', file=sys.stderr)
        sys.exit(1)
    except AssertionError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
