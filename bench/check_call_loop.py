"""Verify ARM64 callee-saved x19..x26 parameter allocation in frame-lowering functions."""
import argparse
import ctypes as ct
from pathlib import Path
import platform
import re
import subprocess as sp
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'

SYSTEM_PROGRAM = '''
partial def ext1(x: u64) : u64 := x * 3 + 1

-- Frame-lowering loop with helper calls and 5 parameters (odd count -> 3 callee pairs).
partial def loopWithCall(ctx: u64, arr: u64, i: u64, n: u64, acc: u64) : u64 :=
  if i >= n then acc else
  let cur := rtLoad(arr + i * 8);
  let y := sys_host_cb(ctx, cur, acc);
  let next := ext1(i);
  loopWithCall(ctx, arr, i + 1, n, acc + y + next)

-- 8-param cyclic permutation self-tail call with a non-tail call inside.
partial def rot8(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, h: u64) : u64 :=
  let bump := ext1(a) + sys_host_cb(0, a, 0);
  if a = 0 then bump + b * 2 + c * 3 + d * 5 + e * 7 + f * 11 + g * 13 + h * 17 else
  rot8(b, c, d, e, f, g, h, a - 1)

-- 7-param function with let aliases and early conditional return.
partial def pick7(p0: u64, p1: u64, p2: u64, p3: u64, p4: u64, p5: u64, p6: u64) : u64 :=
  let s := p0 + p1;
  let u := ext1(p6);
  if p2 = 0 then s + u else
  let t := sys_host_cb(p3, p4, p5);
  s + u + t

-- Single-call non-loop function should stay stack-based without callee saves.
partial def singleCall(a: u64, b: u64) : u64 := ext1(a) + b

partial def main(op: u64, a: u64, b: u64, c: u64) : u64 :=
  if op = 0 then loopWithCall(a, b, 0, c, 0) else
  if op = 1 then rot8(a, 10, 20, 30, 40, 50, 60, b) else
  if op = 2 then pick7(a, b, c, 11, 22, 33, 44) else
  singleCall(a, b)
'''

CHECKED_PROGRAM = '''
def mixNat(n: nat, a: u64, m: nat, b: u64, c: u64) : nat
  requires a < 1000 && b < 1000 && c < 1000
:= if a + b + c > 20 then n + m else n + 1

partial def tailNatPerm(k: u64, acc: nat, step: u64) : nat :=
  if k = 0 || step >= 1000 then acc else tailNatPerm(k - 1, acc + 1, step + 1)

#eval mixNat(1234567890123456789012345, 7, 99, 8, 9)
#eval tailNatPerm(6, 100, 1)
'''


def check(compiler=FIREC):
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        raise RuntimeError('check_call_loop.py requires macOS arm64')
    with tempfile.TemporaryDirectory(prefix='fire-callee-') as scratch:
        tmp = Path(scratch)
        obj = tmp / 'call.o'
        obj.write_bytes(sp.check_output([compiler, '--macos-arm64', '--system', 'call_test'],
                                        input=SYSTEM_PROGRAM.encode(), timeout=30))
        asm = sp.check_output(['/usr/bin/otool', '-tv', str(obj)], text=True)
        assert re.search(r'\bstp\tx19, x20, \[x29, #-0x10\]', asm), f'missing stp x19, x20:\n{asm}'
        assert re.search(r'\bstp\tx25, x26, \[x29, #-0x40\]', asm), f'missing stp x25, x26 (8 params):\n{asm}'
        assert re.search(r'\bldp\tx25, x26, \[x29, #-0x40\]', asm), f'missing ldp x25, x26:\n{asm}'
        assert re.search(r'\bldp\tx19, x20, \[x29, #-0x10\]', asm), f'missing ldp x19, x20:\n{asm}'

        # Check standalone single-call function emits no callee-save spills.
        single_src = 'partial def ext1(x: u64) : u64 := x * 3 + 1\npartial def main(a: u64, b: u64) : u64 := ext1(a / 7) + b\n'
        sobj = tmp / 'single.o'
        sobj.write_bytes(sp.check_output([compiler, '--macos-arm64', '--system', 'single_fn'],
                                         input=single_src.encode(), timeout=30))
        sasm = sp.check_output(['/usr/bin/otool', '-tv', str(sobj)], text=True)
        assert 'x19' not in sasm, f'single-call frame function should not spill x19:\n{sasm}'

        driver = tmp / 'driver.c'
        driver.write_text('''#include <assert.h>
#include <stdint.h>
extern uint64_t call_test(uint64_t, uint64_t, uint64_t, uint64_t);
uint64_t host_cb(uint64_t ctx, uint64_t a, uint64_t b) {
    return ctx + a * 2 + (b & 7);
}
static uint64_t call_with_sentinels(uint64_t op, uint64_t a, uint64_t b, uint64_t c) {
    register uint64_t s19 __asm__("x19") = 0x1111111111111119ULL;
    register uint64_t s20 __asm__("x20") = 0x2222222222222220ULL;
    register uint64_t s21 __asm__("x21") = 0x3333333333333321ULL;
    register uint64_t s22 __asm__("x22") = 0x4444444444444422ULL;
    register uint64_t s23 __asm__("x23") = 0x5555555555555523ULL;
    register uint64_t s24 __asm__("x24") = 0x6666666666666624ULL;
    register uint64_t s25 __asm__("x25") = 0x7777777777777725ULL;
    register uint64_t s26 __asm__("x26") = 0x8888888888888826ULL;
    __asm__ volatile("" : "+r"(s19), "+r"(s20), "+r"(s21), "+r"(s22), "+r"(s23), "+r"(s24), "+r"(s25), "+r"(s26));
    uint64_t res = call_test(op, a, b, c);
    __asm__ volatile("" : "+r"(s19), "+r"(s20), "+r"(s21), "+r"(s22), "+r"(s23), "+r"(s24), "+r"(s25), "+r"(s26));
    assert(s19 == 0x1111111111111119ULL && s20 == 0x2222222222222220ULL);
    assert(s21 == 0x3333333333333321ULL && s22 == 0x4444444444444422ULL);
    assert(s23 == 0x5555555555555523ULL && s24 == 0x6666666666666624ULL);
    assert(s25 == 0x7777777777777725ULL && s26 == 0x8888888888888826ULL);
    return res;
}
int main(void) {
    uint64_t arr[32];
    for (uint64_t i = 0; i < 32; i++) arr[i] = i * 5 + 3;
    uint64_t acc = 0;
    for (uint64_t i = 0; i < 32; i++) {
        uint64_t y = host_cb(100, arr[i], acc);
        acc += y + (i * 3 + 1);
    }
    assert(call_with_sentinels(0, 100, (uintptr_t)arr, 32) == acc);

    // rot8 cycles until slot0 == 0: after 8 shifts starting with a=2,
    // tuple is (a-1=1? trace cleanly): use a=0 -> immediate, a=10 -> hits a=0 cleanly on 1st step!
    uint64_t v[8] = {5, 10, 20, 30, 40, 50, 60, 0};
    // Trace exact Fire rot8(v[0]..v[7]):
    uint64_t cur[8] = {5, 10, 20, 30, 40, 50, 60, 0};
    while (cur[0] != 0) {
        uint64_t next0 = cur[1], next7 = cur[0] - 1;
        for (int i = 0; i < 6; i++) cur[i + 1] = cur[i + 2];
        cur[0] = next0; cur[6] = cur[7]; cur[7] = next7;
    }
    uint64_t exp8 = 1 + cur[1]*2 + cur[2]*3 + cur[3]*5 + cur[4]*7 + cur[5]*11 + cur[6]*13 + cur[7]*17;
    assert(call_with_sentinels(1, 5, 0, 0) == exp8);
    assert(call_with_sentinels(1, 0, 7, 0) == (1 + 10*2 + 20*3 + 30*5 + 40*7 + 50*11 + 60*13 + 7*17));

    assert(call_with_sentinels(2, 7, 8, 0) == (7 + 8 + (44*3 + 1)));
    assert(call_with_sentinels(2, 7, 8, 1) == (7 + 8 + (44*3 + 1) + host_cb(11, 22, 33)));
    assert(call_with_sentinels(3, 5, 9, 0) == (5*3 + 1 + 9));
    return 0;
}
''')
        exe = tmp / 'driver'
        sp.run(['cc', '-arch', 'arm64', '-O2', str(driver), str(obj), '-o', str(exe)], check=True)
        sp.run([str(exe)], check=True, timeout=30)

        # Also test checked #eval with mixed nat + word params & GMP runtime!
        gmp_obj = tmp / 'nat_mix.o'
        gmp_exe = tmp / 'nat_mix'
        gmp_obj.write_bytes(sp.check_output([compiler, '--macos-arm64'],
                                            input=CHECKED_PROGRAM.encode(), timeout=30))
        sp.run(['/bin/sh', str(ROOT / 'bootstrap/link.sh'), 'program', str(gmp_obj), str(gmp_exe)], check=True)
        out = sp.check_output([str(gmp_exe)], text=True, timeout=30)
        want = (
            'mixNat(1234567890123456789012345, 7, 99, 8, 9) = 1234567890123456789012444\n'
            'tailNatPerm(6, 100, 1) = 106\n'
        )
        assert out == want, f'got {out!r}, want {want!r}'
    print('PASS: ARM64 callee-saved x19..x26 parameters verified')
    check_x64_regressions(compiler)


X64_REG_SYSTEM = '''
partial def helperAdd(buf: u64, pos: u64, lim: u64, pat: u64, tag: u64) : u64 :=
  if pos >= lim then lim else rtLoad(buf + pos * 8) + pat + tag

-- 8-param framed self-tail function (SysV x64 GPR let-homes >= 16384):
-- helper results bound to `let` must not shift call arguments in xInvoke.
partial def scan8(buf: u64, pos: u64, lim: u64, pat: u64, pLen: u64, b0: u64, b1: u64, acc: u64) : u64 :=
  if pos >= lim then acc else
  let hit := helperAdd(buf, pos, lim, pat, b0);
  let nxt := helperAdd(buf, pos + 1, lim, pLen, b1);
  if hit = 0 then acc else
  scan8(buf, pos + 1, lim, pat, pLen, b0, b1, acc + hit + nxt)

partial def main(buf: u64, lim: u64) : u64 :=
  scan8(buf, 0, lim, 10, 20, 30, 40, 0)
'''

X64_BYTEFIND_LIB = '''
partial def byteFind(buf: Bytes, i: u64, stop: u64, target: u64) : u64 :=
  if i >= stop || i >= byteLen(buf) then stop else
  if byteGet(buf, i) = target then i else
  byteFind(buf, i + 1, stop, target)

partial def main(buf: Bytes, i: u64, stop: u64, target: u64) : u64 :=
  byteFind(buf, i, stop, target)
'''


def _find_objdump():
    import shutil
    for cand in ('/opt/nanobrew/prefix/bin/llvm-objdump', 'llvm-objdump', 'objdump'):
        found = shutil.which(cand) if '/' not in cand else (cand if Path(cand).is_file() else None)
        if found:
            return found
    return None


def check_x64_regressions(compiler=FIREC):
    native_linux_x64 = platform.system() == 'Linux' and platform.machine().lower() in ('x86_64', 'amd64')
    with tempfile.TemporaryDirectory(prefix='fire-x64-reg-') as scratch:
        tmp = Path(scratch)
        # 1. xInvoke GPR-home arg-shift regression (8-param framed self-tail)
        obj1 = tmp / 'scan8.o'
        obj1.write_bytes(sp.check_output([compiler, '--linux-x64', '--system', 'x64_scan8'],
                                         input=X64_REG_SYSTEM.encode(), timeout=30))
        # 2. xlProbe/xlEH multi-bound regression (byteFind with stop > byteLen and stop == 0)
        obj2 = tmp / 'bf.o'
        obj2.write_bytes(sp.check_output([compiler, '--linux-x64', '--lib', 'x64_bf'],
                                         input=X64_BYTEFIND_LIB.encode(), timeout=30))
        if native_linux_x64:
            drv1 = tmp / 'drv1.c'
            drv1.write_text('''#include <assert.h>
#include <stdint.h>
extern uint64_t x64_scan8(uint64_t buf, uint64_t lim);
int main(void) {
    uint64_t arr[8] = {1, 2, 3, 4, 5, 6, 7, 8};
    uint64_t exp = 0;
    for (uint64_t pos = 0; pos < 6; pos++) {
        uint64_t hit = arr[pos] + 10 + 30;
        uint64_t nxt = (pos + 1 >= 6) ? 6 : (arr[pos + 1] + 20 + 40);
        exp += hit + nxt;
    }
    assert(x64_scan8((uintptr_t)arr, 6) == exp);
    return 0;
}
''')
            exe1 = tmp / 'drv1'
            sp.run(['cc', '-O2', str(drv1), str(obj1), '-o', str(exe1)], check=True)
            sp.run([str(exe1)], check=True, timeout=30)

            drv2 = tmp / 'drv2.c'
            drv2.write_text('''#include <assert.h>
#include <stdint.h>
typedef struct { const uint8_t *ptr; uint64_t len; } FireBytes;
typedef struct { uint64_t value; uint64_t ok; } FireResult;
extern FireResult x64_bf(const FireBytes *buf, uint64_t i, uint64_t stop, uint64_t target);
int main(void) {
    const uint8_t data[10] = "abcdefghij";
    FireBytes b = { data, 10 };
    FireResult r1 = x64_bf(&b, 0, 1000000, 'z');
    assert(r1.ok && r1.value == 1000000);
    FireResult r2 = x64_bf(&b, 0, 0, 'a');
    assert(r2.ok && r2.value == 0);
    FireResult r3 = x64_bf(&b, 0, 10, 'e');
    assert(r3.ok && r3.value == 4);
    FireResult r4 = x64_bf(&b, 10, 100, 'a');
    assert(r4.ok && r4.value == 100);
    return 0;
}
''')
            exe2 = tmp / 'drv2'
            sp.run(['cc', '-O2', str(drv2), str(obj2), '-o', str(exe2)], check=True)
            sp.run([str(exe2)], check=True, timeout=30)
            print('PASS: x64 xInvoke GPR-home and xlProbe multi-bound regressions verified (native linux-x64)')
        else:
            objdump = _find_objdump()
            if objdump is None:
                print('SKIP: x64 disassembly check (no llvm-objdump/objdump found)')
                return
            dis1 = sp.check_output([objdump, '-d', str(obj1)], text=True)
            lines1 = dis1.splitlines()
            for idx, line in enumerate(lines1):
                if 'callq' in line and idx > 0:
                    prev = '\n'.join(lines1[max(0, idx - 6):idx])
                    assert not re.search(r'movq?\s+%(?:rbx|r12),\s*%rdi', prev), (
                        f'GPR home passed as hidden arg0 in %rdi before callq:\n{prev}\n{line}'
                    )
            dis2 = sp.check_output([objdump, '-d', str(obj2)], text=True)
            assert re.search(r'subq?\s+\$0x1,\s*%rsi\b[\s\S]{0,120}?cmpq?\s+%r13,\s*%rsi\b[\s\S]{0,120}?jae\b', dis2), (
                f'byteFind missing xlProbe second-bound probe (sub $1, %rsi; cmp %r13, %rsi; jae):\n{dis2[:2000]}'
            )
            print('PASS: x64 xInvoke GPR-home and xlProbe multi-bound regressions verified (disasm, no Rosetta 2)')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('compiler', nargs='?', type=Path, default=FIREC)
    check(parser.parse_args().compiler)
