#!/usr/bin/env python3
"""RESULT= parity: Fire vs C -O3 on the hbench kernels. Per-run timeout."""
from pathlib import Path
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '.fire-build' / 'hbench'
BENCHES = (
    '01_sieve',
    '02_nbody',
    '03_matmul',
    '04_mandelbrot',
    '05_quicksort',
    '06_sha256',
    '07_hashmap',
    '08_binary_trees',
    '09_json_parse',
    '10_dijkstra',
    '11_fft',
    '12_raytrace',
    '13_lz77',
    '14_blake3',
    '15_regex_nfa',
    '16_mt_mandelbrot',
    '17_mt_matmul',
    '18_mt_raytrace',
    '19_mt_blake3',
    '20_mt_binary_trees',
)
if os.name == 'nt':
    BENCHES = tuple(n for n in BENCHES if '_mt_' not in n)  # the C programs use pthreads
TIMEOUT = 180
# Unallocated 1-source FP encoding previously emitted for FSQRT in lFd.
BAD_FSQRT = 0x1E62C000
GOOD_FSQRT = 0x1E61C000  # fsqrt d0, d0
# ldr Xt, [Xn, Xm, lsl #3]  (option=LSL, S=1 on 64-bit)
LDR_X_LSL3 = 0xF8607800
LDR_X_LSL3_MASK = 0xFFE0FC00
# The loop uses caller-saved d4 for the hoisted FP comparison literal.
FMOV_D4_4 = 0x1E621004  # fmov d4, #4.0
FCMP_D0_D4 = 0x1E642000  # fcmp d0, d4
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
# cmp Xn, Xm, lsr #4  (i > (len-16)/16 ≡ i >= len>>4)
CMP_LSR4 = 0xEB40101F
# ldr/str Dd, [Xn, #imm] (unsigned offset in units of eight bytes)
LDR_D_UOFF = 0xFD400000
STR_D_UOFF = 0xFD000000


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
    return ROOT / 'bench' / 'hbench' / 'c' / f'{name}.c'


def compile_c(name: str, cexe: Path) -> None:
    csrc = c_src(name)
    zig = zig_cc() if os.name == 'nt' else None
    if zig:
        cc = [zig, 'cc', '-O3', '-ffp-contract=off', str(csrc), '-lm', '-o', str(cexe)]
    else:
        if platform.system() == 'Darwin':
            cc_bin = os.environ.get('CC') or shutil.which('clang') or 'clang'
        else:
            cc_bin = os.environ.get('CC') or shutil.which('clang') or shutil.which('gcc') or 'cc'
        cc = [cc_bin, '-std=c11', '-O3', '-ffp-contract=off', '-pthread', str(csrc), '-o', str(cexe), '-lm']
    check_call(cc, f'c {name}')


# Soundness: (x != 0 || ...) under unsigned x>y must stay true; inner if / w=16
# must not steal loopBE fail/body PCs or emit lsr#3 for a 16-byte stride.
LOOP_BE_SRC = r'''
partial def appU64(b: ByteBuf, n: u64) : ByteBuf :=
  let b1 := if n >= 10 then appU64(b, n / 10) else b;
  if byteBufLen(b1) < 17592186044416 then byteBufPush(b1, 48 + (n % 10)) else b1

partial def wr(s: Bytes) : u64 uses [Io] :=
  try Io.write(Io.stdout, s)
  catch Io.Denied then 0
  catch Io.Invalid then 0
  catch Io.Failure then 0

-- Under unsigned x>y, x!=0 is always true (not false). Dropping it would
-- turn `x != 0 || z = 1` into `z = 1` and return 0 when z=0.
partial def tNe(x: u64, y: u64, z: u64, k: u64) : u64 :=
  if k = 0 then 1 else
  if x > y then (if x != 0 || z = 1 then tNe(x, y, z, Bit.sub(k, 1)) else 0) else 7

-- Inner `if x = 0 then 0` must not become the loopBE fail target of i>(len-8)/8.
partial def tInner(s: Bytes, i: u64, x: u64, m: u64) : u64 :=
  if byteLen(s) < 8 then 0 else
  if m = 0 then tInner(s, i, x, 1) else
  if i > (byteLen(s) - 8) / 8 then 99 else
  if x = 0 then 0 else tInner(s, Bit.add(i, 1), x, 1)

-- Same with w=16: loopBE must not cmp lsr#3 or jump into the inner else.
partial def tInner16(s: Bytes, i: u64, x: u64, m: u64) : u64 :=
  if byteLen(s) < 16 then 0 else
  if m = 0 then tInner16(s, i, x, 1) else
  if i > (byteLen(s) - 16) / 16 then 99 else
  if x = 0 then 0 else tInner16(s, Bit.add(i, 1), x, 1)

-- Decrement of an in-range index must still see `i = 0` (not wrap to fail).
-- Rec stays on last-param arm 1 so loopBE can fire.
partial def tDec(s: Bytes, i: u64, m: u64) : u64 :=
  if byteLen(s) < 8 then 0 else
  if m = 0 then tDec(s, i, 1) else
  if m = 1 then (
    if i > (byteLen(s) - 8) / 8 then 0 else
    if i = 0 then 77 else tDec(s, Bit.sub(i, 1), 1)) else 0

-- Unbounded `rec(i-1)` must wrap-exit (return 0), not skip the bound and hang.
partial def tDecWrap(s: Bytes, i: u64, m: u64) : u64 :=
  if byteLen(s) < 8 then 0 else
  if m = 0 then tDecWrap(s, i, 1) else
  if m = 1 then (
    if i > (byteLen(s) - 8) / 8 then 0 else tDecWrap(s, Bit.sub(i, 1), 1)) else 0

-- `if i = 0` in an || then must not leak cell(192) into the m=1 else (hang).
partial def tDecLeak(s: Bytes, i: u64, m: u64) : u64 :=
  if byteLen(s) < 8 then 0 else
  if m = 0 then tDecLeak(s, i, 1) else
  if m = 0 || m = 2 then (
    if i = 0 then 1 else 2
  ) else if m = 1 then (
    if i > (byteLen(s) - 8) / 8 then 0 else tDecLeak(s, Bit.sub(i, 1), 1)) else 0

-- Signed/nonzero `x = 0` else must not skip `x <= 0` via loopSZ.
partial def tSignedNe0(x: u64, m: u64) : u64 :=
  if m = 0 then tSignedNe0(x, 1) else
  if m = 1 then (
    if x = 0 then 1 else if x <= 0 then 77 else 2) else 0

-- Unsigned j>lo proves j!=0; leaf-atom `if j=0 then 10 else 20` must
-- emit 20 (cmov always-false), not xlReg(64+65)=0x81 corrupt code.
partial def tCmov(j: u64, lo: u64, k: u64, m: u64) : u64 :=
  if m = 0 then tCmov(j, lo, k, 1) else
  if j > lo then
    let v := if j = 0 then 10 else 20;
    if k = 0 then v else tCmov(j, lo, Bit.sub(k, 1), 1)
  else
    if k = 0 then 7 else tCmov(j, lo, Bit.sub(k, 1), 1)

partial def main() : u64 uses [Io] :=
  let s := lit("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA");
  let a := tNe(5, 3, 0, 1);
  let b := tInner(s, 0, 1, 0);
  let c := tInner16(s, 0, 1, 0);
  let d := tDec(s, 3, 0);
  let e := tDecWrap(s, 3, 0);
  let f := tDecLeak(s, 3, 0);
  let g := tSignedNe0(0, 0);
  let h := tSignedNe0(5, 0);
  let i := tCmov(5, 3, 0, 0);
  let ok := if a = 1 && b = 99 && c = 99 && d = 77 && e = 0 && f = 0 && g = 1 && h = 2 && i = 20 then 1 else 0;
  let s0 := appU64(byteBuf(0), ok);
  let s1 := if byteBufLen(s0) < 17592186044416 then byteBufPush(s0, 10) else s0;
  let w := wr(byteBufBytes(s1));
  let d0 := byteBufDrop(s1);
  0
'''

LOOP_SH4_SRC = r'''
partial def tSh4(s: Bytes, i: u64, m: u64) : u64 :=
  if byteLen(s) < 16 then 0 else
  if m = 0 then tSh4(s, i, 1) else
  if i > (byteLen(s) - 16) / 16 then 0 else tSh4(s, Bit.add(i, 1), 1)

partial def main() : u64 := tSh4(lit("0123456789abcdef0123456789abcdef"), 0, 0)
'''


def check_loop_be_soundness():
    with tempfile.TemporaryDirectory(prefix='fire-loop-be-') as scratch:
        work = Path(scratch)
        src = work / 'loop_be.fire'
        exe = work / ('loop_be.exe' if os.name == 'nt' else 'loop_be')
        src.write_text(LOOP_BE_SRC)
        check_call(fire_cmd() + ['build', '--release', str(src), '-o', str(exe)],
                   'fire loop_be', cwd=ROOT)
        p = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        if p.returncode != 0 or p.stdout.strip() != '1':
            raise AssertionError(
                f'loop_be soundness rc={p.returncode} stdout={p.stdout!r} stderr={p.stderr!r}')
        sh4_src = work / 'loop_sh4.fire'
        sh4_exe = work / ('loop_sh4.exe' if os.name == 'nt' else 'loop_sh4')
        sh4_src.write_text(LOOP_SH4_SRC)
        check_call(fire_cmd() + ['build', '--release', str(sh4_src), '-o', str(sh4_exe)],
                   'fire loop_sh4', cwd=ROOT)
        data = sh4_exe.read_bytes()
        words = struct.unpack('<%dI' % (len(data) // 4), data[:len(data) // 4 * 4])
        if platform.system() == 'Darwin' and platform.machine() == 'arm64':
            if not any((w & CMP_LSR3_MASK) == CMP_LSR4 for w in words):
                raise AssertionError('loop_sh4 missing cmp xN, xN, lsr #4 for /16')
            if any((w & CMP_LSR3_MASK) == CMP_LSR3 for w in words):
                raise AssertionError('loop_sh4 must not emit cmp lsr #3 for a /16 stride')
    print('loop_be soundness OK')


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


# Read-modify-write must see the latest store even if the two addresses alias:
# 1) j restarts at 0 (j==i in-range)
# 2) then-arm rec(i+1, i+1) (j'==i' every outer step)
# 3) triangular rec(i+1, i+2) but the initial call is (0, 0)
# 4) a variable offset aliases the first field only on the first iteration
LOOP_ALIAS_SRC = r'''
partial def wr(s: Bytes) : u64 uses [Io] :=
  try Io.write(Io.stdout, s)
  catch Io.Denied then 0
  catch Io.Invalid then 0
  catch Io.Failure then 0

partial def walk0(m: MutBytes, i: u64, j: u64) : u64
  requires byteLen(m) >= 168
:=
  if i >= 3 then 0 else
  if j >= 3 then walk0(m, i + 1, 0) else
  let s0 := byteSet64(m, i * 56, Float.add(byteGet64(m, i * 56), 4607182418800017408));
  let s1 := byteSet64(m, j * 56, Float.add(byteGet64(m, j * 56), 4621819117588971520));
  walk0(m, i, j + 1)

partial def walkEq(m: MutBytes, i: u64, j: u64) : u64
  requires byteLen(m) >= 168
:=
  if i >= 3 then 0 else
  if j >= 3 then walkEq(m, i + 1, i + 1) else
  let s0 := byteSet64(m, i * 56, Float.add(byteGet64(m, i * 56), 4607182418800017408));
  let s1 := byteSet64(m, j * 56, Float.add(byteGet64(m, j * 56), 4621819117588971520));
  walkEq(m, i, j + 1)

partial def walkTri(m: MutBytes, i: u64, j: u64) : u64
  requires byteLen(m) >= 168
:=
  if i >= 3 then 0 else
  if j >= 3 then walkTri(m, i + 1, i + 2) else
  let s0 := byteSet64(m, i * 56, Float.add(byteGet64(m, i * 56), 4607182418800017408));
  let s1 := byteSet64(m, j * 56, Float.add(byteGet64(m, j * 56), 4621819117588971520));
  walkTri(m, i, j + 1)

partial def walkOffset(m: MutBytes, i: u64, j: u64) : u64
  requires byteLen(m) >= 168
:=
  if i >= 3 then 0 else
  if j >= 3 then walkOffset(m, i + 1, 0) else
  -- With i=0 the first write changes m[0] from 0 to 1. Both later reads must see 1.
  let s := byteSet64(m, j * 56 + i * 8, Float.add(byteGet64(m, i * 56), 4607182418800017408));
  walkOffset(m, i, j + 1)

partial def chk3(m: MutBytes, a: u64, b: u64, c: u64) : u64
  requires byteLen(m) >= 168
:=
  if byteGet64(m, 0) = a && byteGet64(m, 56) = b && byteGet64(m, 112) = c then 1 else 0

partial def go(z: MutBytes, e: MutBytes, t: MutBytes) : u64
  requires byteLen(z) >= 168 && byteLen(e) >= 168 && byteLen(t) >= 168
:=
  let _0 := walk0(z, 0, 0);
  let _1 := walkEq(e, 0, 0);
  let _2 := walkTri(t, 0, 0);
  let a := chk3(z, 4629841154425225216, 4629841154425225216, 4629841154425225216);
  let b := chk3(e, 4623507967449235456, 4626885667169763328, 4629418941960159232);
  let c := chk3(t, 4623507967449235456, 4622382067542392832, 4626322717216342016);
  if a = 1 && b = 1 && c = 1 then 1 else 0

partial def main() : u64 uses [Io] :=
  let z := byteBuf(168);
  let e := byteBuf(168);
  let t := byteBuf(168);
  let r := go(byteBufMutBytes(z), byteBufMutBytes(e), byteBufMutBytes(t));
  let v := byteBuf(168);
  let k := walkOffset(byteBufMutBytes(v), 0, 0);
  let q := chk3(byteBufMutBytes(v), 4607182418800017408, 4611686018427387904, 4611686018427387904);
  let s := if r = 1 && k = 0 && q = 1 then lit("1\n") else lit("0\n");
  let w := wr(s);
  let d3 := byteBufDrop(v);
  let d0 := byteBufDrop(z);
  let d1 := byteBufDrop(e);
  let d2 := byteBufDrop(t);
  0
'''


def check_loop_alias_rmw() -> None:
    with tempfile.TemporaryDirectory(prefix='fire-loop-alias-') as scratch:
        work = Path(scratch)
        src = work / 'loop_alias.fire'
        exe = work / ('loop_alias.exe' if os.name == 'nt' else 'loop_alias')
        src.write_text(LOOP_ALIAS_SRC)
        check_call(fire_cmd() + ['build', '--release', str(src), '-o', str(exe)],
                   'fire loop_alias', cwd=ROOT)
        p = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        if p.returncode != 0 or p.stdout.strip() != '1':
            raise AssertionError(
                f'loop_alias RMW alias rc={p.returncode} stdout={p.stdout!r} stderr={p.stderr!r}')
    print('loop_alias RMW j==i / i+1,i+1 / triangular(0,0) / variable offset OK')


def check_velocity_reloads(words):
    # Keeping fields in FP registers and fixing them up with FCSEL missed
    # stores at variable offsets. Check the replacement in the pair loop:
    # after sqrt, load and store each velocity, then repeat for the other
    # body. The second load must follow the first store for each field.
    expected = [op + (offset // 8 << 10) for offset in (24, 32, 40) * 2
                for op in (LDR_D_UOFF, STR_D_UOFF)]
    accesses = None
    for w in words:
        if w & 0xFFFFFC00 == GOOD_FSQRT:
            accesses = []
        elif w & 0xFC000000 == 0x14000000:  # unconditional branch
            accesses = None
        elif accesses is not None and (w & 0xFFFFFC00) in expected:
            accesses.append(w & 0xFFFFFC00)
            if accesses == expected:
                return
    raise AssertionError('02_nbody missing ordered FP64 loads and stores for the two velocity updates')


def main():
    check_loop_be_soundness()
    check_loop_alias_rmw()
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
        fr = subprocess.run([str(exe)], capture_output=True, text=True, timeout=TIMEOUT)
        cr = subprocess.run([str(cexe)], capture_output=True, text=True, timeout=TIMEOUT)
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
        check_velocity_reloads(words)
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
        if FMOV_D4_4 not in mw:
            raise AssertionError('04_mandelbrot missing fmov d4, #4.0')
        if FCMP_D0_D4 not in mw[mw.index(FMOV_D4_4) + 1:]:
            raise AssertionError('04_mandelbrot missing fcmp d0, d4 after hoisted 4.0')
    check_formb_invert_fail_expr()
    check_floatd_live_reg_soundness()
    print('hbench RESULT= parity OK')


FLOATD_LIVE_SRC = r'''
partial def wr(s: Bytes) : u64 uses [Io] :=
  try Io.write(Io.stdout, s)
  catch Io.Denied then 0
  catch Io.Invalid then 0
  catch Io.Failure then 0

partial def appU64(b: ByteBuf, n: u64) : ByteBuf :=
  if n >= 10 then
    let b1 := appU64(b, n / 10);
    if byteBufLen(b1) < 17592186044416 then byteBufPush(b1, 48 + n % 10) else b1
  else
    if byteBufLen(b) < 17592186044416 then byteBufPush(b, 48 + n) else b

-- Regression for fawk faP23: Float.add(byteGet64(st, 0), if neg then Float.neg(v) else v)
-- must preserve accumulator in d0 (never emit (-v) + (-v)).
partial def fnegAccum(st: MutBytes, i: u64, n: u64) : u64
  requires byteLen(st) >= 32 && n <= 1000
:=
  if i >= n then byteGet64(st, 0) else
  let isNeg := i % 3 = 2;
  let v := Float.fromU64(i + 1);
  let _ := byteSet64(st, 0, Float.add(byteGet64(st, 0), if isNeg then Float.neg(v) else v));
  fnegAccum(st, i + 1, n)

-- Regression for lFd rr-first Float.div clobbering d1.
partial def fdivTree(st: MutBytes, i: u64, n: u64) : u64
  requires byteLen(st) >= 32 && n <= 1000
:=
  if i >= n then byteGet64(st, 8) else
  let a := Float.fromU64(i + 10);
  let b := Float.fromU64(i + 2);
  let c := Float.fromU64(2);
  let q := Float.div(Float.add(a, b), c);
  let _ := byteSet64(st, 8, Float.add(byteGet64(st, 8), q));
  fdivTree(st, i + 1, n)

partial def main() : u64 uses [Io] :=
  let b0 := byteBuf(32);
  let b1 := byteBufSet64(b0, 0, 0);
  let b2 := byteBufSet64(b1, 1, 0);
  let s1 := fnegAccum(byteBufMut(b2, 0, 32), 0, 10);
  let s2 := fdivTree(byteBufMut(b2, 0, 32), 0, 10);
  let s0 := appU64(byteBuf(0), s1);
  let s0b := if byteBufLen(s0) < 17592186044416 then byteBufPush(s0, 58) else s0;
  let s0c := appU64(s0b, s2);
  let s0d := if byteBufLen(s0c) < 17592186044416 then byteBufPush(s0c, 10) else s0c;
  let _w := wr(byteBufBytes(s0d));
  let _d0 := byteBufDrop(s0d);
  let _d1 := byteBufDrop(b2);
  0
'''


def check_floatd_live_reg_soundness():
    exp_s1 = 0.0
    exp_s2 = 0.0
    for i in range(10):
        v = float(i + 1)
        exp_s1 += (-v) if (i % 3 == 2) else v
        exp_s2 += ((i + 10.0) + (i + 2.0)) / 2.0
    want = f"{struct.unpack('<Q', struct.pack('<d', exp_s1))[0]}:{struct.unpack('<Q', struct.pack('<d', exp_s2))[0]}"
    with tempfile.TemporaryDirectory(prefix='fire-floatd-') as scratch:
        work = Path(scratch)
        src = work / 'floatd.fire'
        exe = work / ('floatd.exe' if os.name == 'nt' else 'floatd')
        src.write_text(FLOATD_LIVE_SRC)
        check_call(fire_cmd() + ['build', '--release', str(src), '-o', str(exe)],
                   'fire floatd', cwd=ROOT)
        p = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        if p.returncode != 0 or p.stdout.strip() != want:
            raise AssertionError(
                f'floatd live-reg soundness mismatch: want={want!r} got={p.stdout.strip()!r} rc={p.returncode} err={p.stderr!r}')
    print('floatd live-reg soundness OK')


if __name__ == '__main__':
    try:
        main()
    except subprocess.TimeoutExpired as e:
        print(f'timed out: {e}', file=sys.stderr)
        sys.exit(1)
    except AssertionError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
