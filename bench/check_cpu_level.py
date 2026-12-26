#!/usr/bin/env python3
"""What a program asks of the CPU.

The code for linux-x64, windows-x64 and macos-x64 runs on every x86-64 CPU, that for linux-arm64 and windows-arm64 on
every ARMv8.0 CPU, that for macos-arm64 on every Apple CPU, and that for linux-x64-v3 on every CPU that passes the test
below. So this check compiles the five tools, the kernels of bench/hbench and bench/languages and the programs of
check_loop_registers.py and check_random_loops.py for all targets and compares every instruction with a list of those
that the level has. The lists hold what the compiler emits today: add a new one only after looking up its level.

Float operations on x64 round after every step, in a loop as elsewhere, so there is no fused multiply-add. Loops over
Floats of 53 bits must agree with C, and Float.floor, which has an SSE2 form and one for v3, with floor() on all edges;
natively, with the Windows ABI, on an Opteron without SSE3 and, for v3, on a Haswell without FMA.

A linux-x64-v3 program on a CPU that it cannot use must end with status 127, one line on stderr and nothing on
stdout, before any instruction of its level runs. Where it does run, the test must leave the
arguments and the registers of the caller alone. A virtual machine traps CPUID
(9 us or more), so there may be two in a program and none in one for linux-x64.

QEMU plays the CPUs: old models, and Haswell without one feature at a time. It
has no CPU whose system does not save the AVX registers; there XGETBV is
replaced in the program by code that says so. With Zig on PATH the program that
`firec build` links is checked as well: static, no loader, the same answers.

--activation-only runs just the eight compiler checks for issue #182. Each
checks that choosing the fallback changes the code of a checked program
on both macOS and Linux targets. Neither target needs an emulator.

--mutations also builds compilers with one part of the test broken, or with an
instruction of a wrong level or a wrong rounding, and requires that this check
fails on them.
"""
import argparse
from bisect import bisect
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile

import check_loop_registers as shapes
import check_random_loops as loops
from check_byte_masks import ROOT, DEFAULT_FIREC, compile_obj as compile_case, mutant, variants

# The answer needs all arguments and two kinds of 32-byte scans.
PROGRAM = '''
partial def scan(b: Bytes, i: u64, c: u64) : u64 :=
  if i >= byteLen(b) then byteLen(b) else
  if byteGet(b, i) = c then i else scan(b, i + 1, c)
def count(b: Bytes) : u64 := byteCount(b, 0, byteLen(b), 97)
partial def main() : u64 uses [Cli] :=
  if Cli.argc() != 4 then 1 else
  let a := Cli.arg(1);
  if count(byteBufBytes(a)) = 97 && scan(byteBufBytes(a), 0, 98) = 77 then 42 else 2
'''
ARGS = ['a' * 77 + 'b' + 'a' * 20, 'second', '']
STATUS = 42
MESSAGE = re.compile(rb'this program needs an x86-64-v3 CPU [ -~]*linux-x64 build\n')
CPUID, XGETBV = b'\x0f\xa2', b'\x0f\x01\xd0'
# Nehalem has no AVX, Sandy Bridge has no MOVBE, Haswell has all of v3.
OLD = ['qemu64', 'Nehalem', 'SandyBridge', 'IvyBridge'] + ['Haswell,-' + f for f in (
    'avx', 'avx2', 'bmi1', 'bmi2', 'abm', 'movbe', 'popcnt', 'xsave')]
NEW = ['Haswell', 'Haswell,-fma', 'max']  # no part of the test asks for FMA
# What takes the place of XGETBV: xor eax, eax or mov al, n, and a nop.
UNSAVED = {'no answer': b'\x31\xc0\x90', 'XMM only': b'\xb0\x03\x90', 'YMM only': b'\xb0\x05\x90'}

# (what is broken, code, broken code)
MUTATIONS = [
    ('no test at all', '(if ce(9)=0 then 0 else xCpu())', '0'),
    ('MOVBE', 'xNeed(1,415236096)', 'xNeed(1,411041792)'),
    ('POPCNT', 'xNeed(1,415236096)', 'xNeed(1,406847488)'),
    ('AVX and OSXSAVE', 'xNeed(1,415236096)', 'xNeed(1,12582912)'),
    ('XMM registers', 'xNeed(0,6)', 'xNeed(0,4)'),
    ('YMM registers', 'xNeed(0,6)', 'xNeed(0,2)'),
    ('BMI1', 'xNeed(3,296)', 'xNeed(3,288)'),
    ('AVX2', 'xNeed(3,296)', 'xNeed(3,264)'),
    ('BMI2', 'xNeed(3,296);let h:=jF(243,15,189,219);let d:=xNeed(3,23)', 'xNeed(3,40);let h:=jF(243,15,189,219);let d:=xNeed(3,26)'),
    ('LZCNT', 'xNeed(3,23)', 'xNeed(3,0)'),
    ('LZCNT as BSR', 'jF(243,15,189,219)', 'jF(144,15,189,219)'),
    ('subleaf of leaf 7', 'bF(0,7)+bF(1,0)', 'bF(0,7)+bF(1,1)'),
    ('stdout', 'bF(7,2)+bF(2', 'bF(7,1)+bF(2'),
    ('end of the line', 'bF(2,lE(s)+1)', 'bF(2,lE(s))'),
    ('status', 'bF(7,127)', 'bF(7,126)'),
    ('rbx of the caller', 'let i:=a3(76,137,195)', 'let i:=0'),
    ('argc', 'let e:=a3(73,137,216)', 'let e:=a3(73,137,216)+bF(7,1)'),
    ('a third CPUID', 'let h:=jF(243', 'let h:=bA(15,162)+jF(243'),
]

# VFMADD231SD g, y, z for x + y * z with y and z in registers
FUSED = ('''let y:=xlEI(b,i,g,0);if y=32 then 32 else if k=4&&ce(j)=127&&e8(j)=6&&ce(e2(j))=5&&xlX(xlR(e2(j)))&&ce(e5(e2(j)))=5&&xlX(xlR(e5(e2(j))))then '''
         '''(let fa:=xlR(e2(j))-16;let fb:=xlR(e5(e2(j)))-16;let fc:=a3(196,66+(1-g/8)*128+(1-fb/8)*32,(15-fa)*8+129);let fd:=bA(185,192+g%8*8+fb%8);0)else if xlSR(b,j)''')
# An instruction of a wrong level or a wrong result: (what, target whose code shows it or None, file, code, broken code)
WRONG_CODE = [
    ('AVX for a Float operation', 'linux-x64', 'xloop.fire', 'if ce(9)=1 then xlVe(f,g,n,m,3)', 'if true then xlVe(f,g,n,m,3)'),
    ('AVX2 wherever the system is Windows', 'windows-x64', 'xloop.fire', 'let E:=ce(9);', 'let E:=if aP()then 1 else 0;'),
    ('FMA', 'linux-x64-v3', 'xloop.fire', 'xlVe(89,1,1,0,5)+xlVe(88,2,2,1,5)', 'a3(196,226,245)+bA(184,208)'),
    ('ROUNDSD', 'macos-x64', 'bytebuf.fire', 'def xFlr():=if ce(9)=1 then', 'def xFlr():=if true then'),
    ('POPCNT and TZCNT in a scan of bits', 'linux-x64', 'xloop.fire', 'ce(9)=1&&ce(c)=19&&', 'ce(c)=19&&'),
    ('LSE outside macOS', 'linux-arm64', 'atomics.fire', 'else if taM()then atLL(b,a,c,j,e)', 'else if true then atLL(b,a,c,j,e)'),
    ('x + s * a in vectors is rounded once', None, 'xloop.fire', 'xlVe(89,1,1,0,5)+xlVe(88,2,2,1,5)', 'a3(196,226,245)+bA(184,208)'),
    ('x + y * z is rounded once', None, 'xloop.fire', 'let y:=xlEI(b,i,g,0);if y=32 then 32 else if loSP(b,j)', FUSED),
    ('the second operand overwritten', None, 'xloop.fire', 'xlPd(40,g,n)+xlSd(f,g,m)', 'xlPd(40,g,m)+xlSd(f,g,n)'),
    ('floor rounds to zero', None, 'bytebuf.fire', '+a3(72,131,217)+a7(0)', ''),
    ('floor makes -0.0 to 0', None, 'bytebuf.fire', '+a3(72,9,200)', '+a3(72,137,200)'),
    ('floor of 2^63 and more', None, 'bytebuf.fire', '+b4(1075)', '+b4(1088)'),
    ('floor keeps 2^51 + 0.5', None, 'bytebuf.fire', '+b4(1075)', '+b4(1074)'),
]

# Values that live across the call fill all registers that a function has to keep.
SHIM = '''
#include <stdint.h>
uint64_t fire_main(int, char **);
volatile uint64_t v[8] = {11, 22, 33, 44, 55, 66, 77, 88};
int main(int argc, char **argv) {
  uint64_t a = v[0], b = v[1], c = v[2], d = v[3], e = v[4], f = v[5], g = v[6], h = v[7];
  uint64_t r = fire_main(argc, argv);
  if (a != v[0] || b != v[1] || c != v[2] || d != v[3] || e != v[4] || f != v[5] || g != v[6] || h != v[7]) return 99;
  return (int)r;
}
'''

# The instructions of each level, as objdump names them. x86-64-v1 ends with SSE2. A CPU without TZCNT runs it as BSF, which
# leaves the target alone for 0; the compiler puts 64 there first, so the answer is the same.
X64 = set('''
    adc add addpd addsd and bsf btc bts call cmova cmovae cmovb cmovbe cmove cmovl cmovne cmp cmpq cmpxchg cvtsi2sd cvttsd2si div divsd imul ja jae jb
    jbe je jge jl jmp jne jp js lea leave mov movabs movapd movd movdqa movdqu movq movsd movupd movzbl movzbq mul mulpd mulsd neg nop not or paddb paddq
    pand pcmpeqb pminub pmovmskb pop por psadbw pshufd pslld psubb punpcklbw punpcklqdq punpcklwd push pxor ret ror sbb seta setae setb setbe sete setl
    setne shl shr sqrtsd sub subsd test tzcnt ucomisd unpcklpd xadd xchg xor xorpd'''.split())
# AVX with SSE4.1, AVX2, BMI1, BMI2 and POPCNT, and what the test at the start needs. FMA is not one of the features that it asks for.
V3 = set('''
    cpuid lzcnt popcnt roundsd shlx syscall tzcnt vaddpd vaddsd vbroadcastsd vextracti128 vmovd vmovdqa vmovdqu vmovupd vmulpd vmulsd vpaddb vpaddq
    vpand vpbroadcastb vpcmpeqb vpminub vpmovmskb vpor vpsadbw vpsubb vpxor vsubsd vzeroupper xgetbv'''.split())
# ARMv8.0, so an atomic operation is a loop with LDAXR and STLXR.
ARM = set('''
    add adds adr and b b.cc b.cs b.eq b.ge b.gt b.hi b.le b.ls b.lt b.mi b.ne b.pl bl cbnz cbz ccmp cinc clrex clz cmeq cmhi cmn cmp cnt csel cset
    csinc csinv dup eor fadd fcmp fcsel fcvtzs fdiv fmadd fmla fmov fmsub fmul fneg fnmsub frintm fsqrt fsub ld1 ld4 ldar ldaxr ldp ldr ldrb ldur lsl
    lsr madd mov movi movk msub mul mvn neg nop orr rbit ret ror scvtf shrn sri stlr stlxr stp str strb stur sub subs uaddlv ubfx ucvtf udiv umaxv uminv
    umov umulh'''.split())
# The atomic instructions of ARMv8.1 (LSE), which every Apple CPU has, and the system call of macOS.
APPLE = set('''
    casal ldaddal ldclral ldeoral ldsetal lduminal svc swpal'''.split())
LEVELS = {'linux-x64': X64, 'windows-x64': X64, 'macos-x64': X64, 'linux-x64-v3': X64 | V3,
          'linux-arm64': ARM, 'windows-arm64': ARM, 'macos-arm64': ARM | APPLE}

# A loop of n rounds on Floats of 53 bits: (Fire, the same in C)
FLOATS = [
    # Both factors in registers. The sum is rounded a second time.
    ('''
partial def go(n: u64, x: u64, y: u64, s: u64) : u64 :=
  if n = 0 then s else go(n - 1, y, x, Float.sub(Float.add(s, Float.mul(x, y)), Float.mul(y, y)))
''' + shapes.MAIN + 'go(n, f, g, f)', '''
  double x = D(f), y = D(g), s = x;
  for (; n; n--) { double t = x; s = s + x * y - y * y; x = y; y = t; }
  return U(s);'''),
    # Results that go to a third register, whichever operand is needed again.
    ('''
partial def go(n: u64, x: u64, y: u64, s: u64) : u64 :=
  if n = 0 then Bit.xor(s, y) else
  let d := Float.sub(x, y);
  let e := Float.mul(y, x);
  go(n - 1, Float.add(d, y), Float.div(e, 4611686018427387904), Float.add(Float.sub(e, d), s))
''' + shapes.MAIN + 'go(n, f, g, f)', '''
  double x = D(f), y = D(g), s = x;
  for (; n; n--) { double d = x - y, e = y * x; x = d + y; y = e / 2; s = e - d + s; }
  return U(s) ^ U(y);'''),
    # m[j] := m[j] + s * a[j + 1], four vectors at a time and the rest one by one.
    ('''
partial def go(m: MutBytes, a: Bytes, j: u64, o: u64, s: u64, p: u64, n: u64) : u64
  requires byteLen(m) >= 384 && byteLen(a) >= 384
:=
  if j >= n then 0 else
  if p > 376 || o > 376 then 0 else
  let w := byteSet64(m, o, Float.add(byteGet64(m, o), Float.mul(s, byteGet64(a, p))));
  go(m, a, Bit.add(j, 1), Bit.add(o, 8), s, Bit.add(p, 8), n)
''' + shapes.MAIN + 'if byteLen(m) < 384 || byteLen(a) < 384 then 0 else go(m, a, 0, 0, f, 8, n)', '''
  if (m->n < 384 || a->n < 384) return 0;
  for (u64 j = 0; j < n && j < 47; j++) { u64 x = U(D(load(m, j * 8)) + D(f) * D(load(a, j * 8 + 8))); memcpy(m->p + j * 8, &x, 8); }
  return 0;'''),
]
FLOOR = ('partial def main(x: u64) : u64 := Float.floor(x)', '''
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef struct { uint64_t v, ok; } Res;
extern Res @ABI@ floored(uint64_t);
static double D(uint64_t x) { double d; memcpy(&d, &x, 8); return d; }
static uint64_t U(double d) { uint64_t x; memcpy(&x, &d, 8); return x; }
static int wrong(uint64_t x) {
  uint64_t got = floored(x).v, want = U(floor(D(x)));
  if (isnan(D(x)) ? got == x || got == (x | 1ull << 51) : got == want) return 0;  // ROUNDSD makes a NaN quiet
  printf("floor(%016llx) = %016llx, not %016llx\\n", (unsigned long long)x, (unsigned long long)got, (unsigned long long)want);
  return 1;
}
int main(void) {
  static const double edges[] = {0, 0x1p-1074, 0x1p-1022, 0.5, 1, 1.5, 3, 0x1p31, 0x1p32, 0x1p51, 0x1p52 - 0.5, 0x1p52, 0x1p52 + 1, 0x1p53, 0x1p62, 0x1p63, 0x1p64, 0x1.fffffffffffffp1023, INFINITY, NAN};
  uint64_t bad = 0, x = 88172645463325252ull;
  for (unsigned k = 0; k < sizeof edges / sizeof *edges; k++) for (int d = -3; d <= 3; d++) for (uint64_t sign = 0; sign < 2; sign++) bad += wrong(U(edges[k]) + d ^ sign << 63);
  for (int k = 0; k < 100000; k++) {
    x ^= x << 13; x ^= x >> 7; x ^= x << 17;
    bad += wrong(x) + wrong(x & 0x800FFFFFFFFFFFFF | (1019 + (x >> 52) % 64) << 52);  // 2^-4 to 2^59
  }
  return bad != 0;
}''')


def tool(*args):
    return subprocess.run([str(a) for a in args], capture_output=True, text=True, check=True).stdout


def compile_obj(firec, target):
    res = subprocess.run([str(firec), '--' + target], input=PROGRAM.encode(), capture_output=True)
    assert res.returncode == 0, f'{target}: {res.stderr.decode().strip()}'
    return res.stdout


def answer(command):
    res = subprocess.run([str(c) for c in command] + ARGS, capture_output=True)
    # QEMU itself warns about features of a CPU model that it cannot play.
    err = b''.join(x for x in res.stderr.splitlines(True) if b'warning: TCG' not in x)
    return res.returncode, res.stdout, err


def runs(label, command):
    got = answer(command)
    assert got == (STATUS, b'', b''), f'{label}: {got}'


def refuses(label, command):
    code, out, err = answer(command)
    assert code == 127 and out == b'' and MESSAGE.fullmatch(err), f'{label}: status {code}, stdout {out}, stderr {err}'


def check(firec, work, qemu, native, quiet=False):
    say = (lambda *_: None) if quiet else (lambda *a: print(*a, flush=True))
    shim = work / 'shim.c'
    shim.write_text(SHIM)

    def link(name, code):
        obj, exe = work / f'{name}.o', work / name
        obj.write_bytes(code)
        tool('objcopy', '--redefine-sym', 'main=fire_main', obj)
        tool('cc', '-O2', shim, obj, ROOT / 'runtime/os.c', '-pthread', '-o', exe)
        return exe
    code = compile_obj(firec, 'linux-x64-v3')
    assert (code.count(CPUID), code.count(XGETBV)) == (2, 1), f'{code.count(CPUID)} CPUID and {code.count(XGETBV)} XGETBV'
    plain = compile_obj(firec, 'linux-x64')
    assert CPUID not in plain and XGETBV not in plain, 'the plain target asks the CPU'
    say('PASS two CPUID and one XGETBV in linux-x64-v3, none in linux-x64')
    exe = link('v3', code)
    unsaved = {name: link('v3-' + name.replace(' ', '-'), code.replace(XGETBV, patch)) for name, patch in UNSAVED.items()}
    if native:
        runs('this CPU', [exe])
        for name, other in unsaved.items():
            refuses(f'this CPU, saved: {name}', [other])
        say('PASS this CPU: runs; refused when the system saves too little')
    if qemu:
        for cpu in OLD:
            refuses(cpu, [qemu, '-cpu', cpu, exe])
        for cpu in NEW:
            runs(cpu, [qemu, '-cpu', cpu, exe])
            for name, other in unsaved.items():
                refuses(f'{cpu}, saved: {name}', [qemu, '-cpu', cpu, other])
        runs('plain on qemu64', [qemu, '-cpu', 'qemu64', link('plain', plain)])
        say(f'PASS QEMU: {", ".join(OLD)} refused; {", ".join(NEW)} run')


def check_linked(firec, work, qemu, native):
    """What `firec build` makes with Zig: a static file that needs no loader."""
    source, exe = work / 'program.fire', work / 'program'
    source.write_text(PROGRAM)
    tool(firec, 'build', '--release', '--target', 'linux-x64-v3', source, '-o', exe)
    text = tool('readelf', '-lWd', exe)
    assert 'INTERP' not in text and 'NEEDED' not in text, text
    if native:
        runs('static, this CPU', [exe])
    if qemu:
        refuses('static, Nehalem', [qemu, '-cpu', 'Nehalem', exe])
        runs('static, Haswell', [qemu, '-cpu', 'Haswell', exe])
    print('PASS firec build --target linux-x64-v3: static, the same answers', flush=True)


def code_of(obj, arm):
    """The code in an ELF, COFF or Mach-O object, with no-ops for the texts in it. A text stands behind a jump over it,
    and the instruction before that jump takes its address."""
    word = lambda form, at: struct.unpack_from('<' + form, obj, at)
    if obj[:4] == b'\x7fELF':
        (table,), (size, count, names) = word('Q', 40), word('HHH', 58)
        sections = [word('IIQQQQ', table + size * k) for k in range(count)]
        start, length = next(x[4:] for x in sections if obj[sections[names][4] + x[0]:].startswith(b'.text\0'))
    elif obj[:4] == b'\xcf\xfa\xed\xfe':
        assert word('I', 32) == (25,), 'the first load command of a Mach-O object is not its segment'
        length, start = next(word('QI', at + 40) for at in range(104, 104 + 80 * word('I', 96)[0], 80) if obj[at:at + 7] == b'__text\0')
    else:
        length, start = next(word('II', at + 16) for at in range(20, 20 + 40 * word('H', 2)[0], 40) if obj[at:at + 6] == b'.text\0')
    code, at = bytearray(obj[start:start + length]), 0
    text = re.compile(rb'[\x40-\x5f]\0\0\x10(...\x14)' if arm else rb'[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]\x05\0\0\0\xe9(....)', re.S)
    while m := text.search(code, at):
        jump, at = int.from_bytes(m[1], 'little'), m.end()
        end = at + (jump % 2**26 * 4 - 4 if arm else jump)
        if end <= len(code) and not (arm and at % 4):
            code[at:end] = b'\x1f\x20\x03\xd5' * (end // 4 - at // 4) if arm else b'\x90' * (end - at)
            at = end
    return bytes(code)


# Choose the fallback for one optimization at a time. A compiler that silently
# stops using it can still pass every runtime comparison with the C oracle.
ACTIVATION = [
    ('LoopCall', 'call_saves_live', 'loop.fire', '!lCx(a,r,0)then 32', 'true then 32'),
    ('StackForward', 'general_many', 'x64.fire', 'xLast(a)&&xTemp(e)then', 'false then'),
    ('SlotReg', 'general_many', 'arm.fire', 'if p<ce(209)||p=0||k=0 then 32', 'if true then 32'),
    ('GeneralPath', 'general_merge', 'generate.fire', 'cgOK(e)&&cgInst(e,n)then 0', 'false then 0'),
    ('MaskBlock', 'block_shared', 'loop.fire', 'e1(n)=v&&lMk(pc()-1,e2(n),n)', 'false'),
    ('LoopConst', 'const_registers', 'loop.fire', 'if o then lKy(h)else h', 'h'),
    ('ArmFuse', 'fuse_fields', 'loop.fire', 'let u:=s<64&&g>0&&g<64;', 'let u:=false;'),
    ('BranchCse', 'branch_kept', 'loop.fire', 'if lGe(s,185,3)then 0 else Cl(185)', 'Cl(185)'),
]


def check_activation(firec, work, sources):
    """Use the real proof checker for the witnesses, including the fallback builds."""
    for model, name, file, old, new in ACTIVATION:
        assert (ROOT / 'proofs' / f'{model}.lean').is_file(), f'missing model {model}'
        other = mutant(firec, work, sources, file, old, new)
        arch = 'x64' if model == 'StackForward' else 'arm64'
        for system in ('linux', 'macos'):
            target = f'{system}-{arch}'

            def emit(compiler, source):
                obj = compile_case(compiler, work, name, source, ['--' + target, '--lib', 'k'])
                return code_of(obj.read_bytes(), arch == 'arm64')

            # Control for the wrapper with exactly the same parameter and result types.
            plain = shapes.MAIN + 'n'
            assert emit(firec, plain) == emit(other, plain), f'{target} {model}: changed the control'
            case = shapes.PROGRAMS[name][0]
            assert emit(firec, case) != emit(other, case), f'{target} {model}: inactive in {name}'
        print(f'PASS {model}: active in {name} on Linux and macOS {arch}', flush=True)


def check_levels(quick, work, targets=LEVELS, pool=None):
    """Every instruction of every program is in the list of its target. quick is a compiler that proves nothing."""
    files = [*sorted((ROOT / 'examples/tools/pure').glob('*.fire')), *sorted((ROOT / 'bench/hbench').glob('*.fire')), *sorted((ROOT / 'bench/languages').glob('*.fire'))]
    sources = [(path.stem, [], path.read_text()) for path in files]
    sources += [(name, ['--lib', 'k'], program[0]) for name, program in shapes.PROGRAMS.items()] + [('floor', ['--lib', 'k'], FLOOR[0])]
    sources += [(f'{make.__name__}({k})', ['--system', 'k'] if make is loops.system_loop else ['--lib', 'k'], make(k))
                for make in (loops.random_loop, loops.random_calls, loops.random_inlined, loops.random_buffers, loops.word_loop, loops.system_loop, loops.random_states) for k in range(1, 41)]
    for target in targets:
        arm = 'arm64' in target
        objdump = shutil.which('aarch64-linux-gnu-objdump') if arm else 'objdump'
        if not objdump:
            print(f'SKIP the instructions of {target} (needs aarch64-linux-gnu-objdump)')
            continue

        def compiled(case):
            res = subprocess.run([str(quick), f'--{target}', *case[1]], input=case[2].encode(), capture_output=True, timeout=600)
            if target.startswith('windows') and b'requires macOS or Linux' in res.stderr:
                return b''
            assert res.returncode == 0, f'{case[0]} for {target}: {res.stderr.decode().strip()}'
            return code_of(res.stdout, arm) + (b'' if arm else b'\x90' * 16)
        codes = list(map(compiled, sources) if pool is None else pool.map(compiled, sources))
        starts = [sum(map(len, codes[:k])) for k in range(len(codes))]
        (work / 'code').write_bytes(b''.join(codes))
        listing = re.findall(r'^ *([0-9a-f]+):\t[0-9a-f ]+\t(?:(?:lock|rep\S*|rex\S*) )*(\S+) *(.*)', tool(objdump, '-D', '-b', 'binary', '-m', 'aarch64' if arm else 'i386:x86-64', work / 'code'), re.M)
        assert len(listing) > len(codes[0]) / 16, f'{target}: only {len(listing)} instructions'
        newer = {}
        for at, op, rest in listing:
            if op not in LEVELS[target]:
                newer.setdefault(op, (sources[bisect(starts, int(at, 16)) - 1][0], f'{op} {rest}'.strip()))
        assert not newer, f'{target}: not in the list of this level: ' + ', '.join(f'{text} in {name}' for name, text in newer.values())
        yield target, len(listing), {op for _, op, _ in listing}


def check_floats(firec, work, qemu, old=True):
    """Loops over Floats round as C does, and Float.floor is floor(). old: also with the oldest CPUs that QEMU has."""
    sources, wrong = [fire for fire, _ in FLOATS], []
    want = tool(*shapes.build(firec, work, None, [c for _, c in FLOATS], words=True), 'all').splitlines()
    for variant in variants():
        name, target, form, *_ = variant
        if 'x64' not in target or form == '--system':
            continue
        exe, = shapes.build(firec, work, variant, sources, words=True)
        abi = '__attribute__((ms_abi))' if target == 'windows-x64' else ''
        obj, floor = work / 'floored.o', work / 'floor'
        res = subprocess.run([str(firec), f'--{target}', form, 'floored'], input=FLOOR[0].encode(), capture_output=True)
        assert res.returncode == 0, res.stderr.decode()
        obj.write_bytes(res.stdout)
        if abi:
            tool('objcopy', '-I', 'pe-x86-64', '-O', 'elf64-x86-64', obj)
        (work / 'floor.c').write_text(FLOOR[1].replace('@ABI@', abi))
        tool('cc', '-O1', *['-Wl,-z,noexecstack'] * bool(abi), work / 'floor.c', obj, '-o', floor, '-lm')
        cpus = [[]] + [[qemu, '-cpu', 'Haswell,-fma' if target == 'linux-x64-v3' else 'Opteron_G1,-sse3']] * bool(qemu and old)
        for cpu in cpus:
            label = ' on '.join([name, *cpu[2:]])
            bad = loops.differences([*cpu, exe, 'all'], want)
            wrong += [f'{label}: loop {k}, {text}' for k, text in bad.items()]
            res = subprocess.run([*cpu, str(floor)], capture_output=True, text=True)
            if res.returncode:
                wrong.append(f'{label}: {res.stdout.splitlines()[0] if res.stdout else f"Float.floor ends with {res.returncode}"}')
    assert not wrong, '; '.join(wrong[:3])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--firec', type=Path, default=DEFAULT_FIREC)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument('--activation-only', action='store_true', help='check only the code generators reviewed in #182')
    scope.add_argument('--mutations', action='store_true', help='also check that broken tests of the CPU and wrong code are caught')
    parser.add_argument('--jobs', type=int, default=len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else os.cpu_count())
    args = parser.parse_args()
    if platform.system() not in ('Darwin', 'Linux'):
        if args.activation_only:
            parser.error('activation checks need a native macOS or Linux compiler')
        print('SKIP needs macOS or Linux')
        return 0
    (ROOT / '.fire-build').mkdir(exist_ok=True)
    sources = {p.name: p.read_text() for p in sorted((ROOT / 'bootstrap').glob('*.fire'))}
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='fire-activation-') as td:
        check_activation(args.firec.resolve(), Path(td), sources)
    if args.activation_only:
        return 0
    if (platform.system(), platform.machine()) != ('Linux', 'x86_64'):
        print('SKIP CPU instruction checks require an x86-64 Linux host')
        return 0
    flags = set(re.search(r'^flags\s*:(.*)', Path('/proc/cpuinfo').read_text(), re.M)[1].split())
    native = {'avx2', 'bmi1', 'bmi2', 'popcnt', 'abm', 'movbe'} <= flags
    qemu = shutil.which('qemu-x86_64') or shutil.which('qemu-x86_64-static')
    if not native:
        print('SKIP runs on this CPU, which is below x86-64-v3')
    if not qemu:
        print('SKIP other CPUs (needs qemu-x86_64)')
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='fire-cpu-level-') as td:
        work, firec = Path(td), args.firec.resolve()
        check(firec, work, qemu, native)
        assert sources['core.fire'].count(loops.PROOFS[0]) == 1
        # check_levels and check_floats compile programs that other checks prove
        quick = sources | {'core.fire': sources['core.fire'].replace(*loops.PROOFS)}
        with ThreadPoolExecutor(args.jobs) as pool:
            unproved = mutant(firec, work, quick, 'core.fire', loops.PROOFS[1], loops.PROOFS[1])
            for target, count, ops in check_levels(unproved, work, pool=pool):
                print(f'PASS {target}: {count} instructions of {len(ops)} kinds, all of its level', flush=True)
        check_floats(unproved, work, qemu)
        print('PASS x64: loops over Floats and Float.floor agree with C' + ', also on old CPUs' * bool(qemu), flush=True)
        if shutil.which('zig'):
            check_linked(ROOT / 'firec', work, qemu, native)
        else:
            print('SKIP the linked program (needs zig)')
        if args.mutations:
            cases = [(name, None, 'xfunction.fire', old, new, sources) for name, old, new in MUTATIONS] + [(*case, quick) for case in WRONG_CODE]
            for name, target, file, old, new, files in cases:
                broken = mutant(firec, work, files, file, old, new)
                try:
                    if files is sources:
                        check(broken, work, qemu, native, quiet=True)
                    elif target:
                        list(check_levels(broken, work, [target]))
                    else:
                        check_floats(broken, work, qemu, old=False)
                except AssertionError as e:
                    print(f'CAUGHT {name}: {e}', flush=True)
                    continue
                raise AssertionError(f'NOT CAUGHT: {name}: {old!r} -> {new!r}')
    print('OK CPU level')
    return 0


if __name__ == '__main__':
    sys.exit(main())
