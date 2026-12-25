#!/usr/bin/env python3
"""Ways out of a loop, functions without a loop and names inside a test, in x86-64 registers.

The rules are proved for a small model in proofs/ExitArms.lean. This breaks each of them in a copy of
the compiler, and random loops (fuzz_loops.py) must notice. Without the break they must all be right.
Then two loops that once needed a stack frame, or read a buffer's address before every access, must
not do so again.

usage: check_exit_arms.py [--arm64]
"""
import argparse
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from fuzz_loops import build_and_run, prepare

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
FUZZ = [sys.executable, '-B', ROOT / 'bench/fuzz_loops.py']

# (name, code, broken code). xlRx also restores the names, but no loop is known that needs it: its callers do so too.
BROKEN = [
    ('the names keep the registers they had in the first arm', 'let o:=xlEx(e3(e),i);let r:=xl(S);o&&', 'let o:=xlEx(e3(e),i);let r:=0;o&&'),
    ('the names keep the registers of a failed attempt', '+put(248,m)+xl(S);0)', '+put(248,m);0)'),
    ('a test that may be skipped moves a name', 'if v=32||(S!=0&&!xlKp(e2(S)))then 99', 'if v=32 then 99'),
    ('a way out does not return', 'let a:=aF(0,l);let b:=xlRet();true', 'let a:=aF(0,l);true'),
    ('a - b, computed in the register of b', 'if!x then aF(h,q)else if o=143 then a3(72+h/8,247,216+h%8)else 0', 'if!x then aF(h,q)else 0'),
    ('a value that moves to xmm3 to xmm7 is not copied', 'let x:=n+16;let d:=aF(x,g);', 'let x:=n+16;let d:=if n<8 then 0 else aF(x,g);'),
    ('x - 1, but not below 0, looks at the wrong flag of the difference', 'let s:=aX(11,l,1);let g:=aN(66,l,d);l', 'let s:=aX(11,l,1);let g:=aN(68,l,d);l'),
    ('a comparison as a value keeps the upper bits of its register', 'let b:=a7(192+l%8);let m:=a3(64+l/8*5,15,182);let n:=a7(192+l%8*9);l', 'let b:=a7(192+l%8);l'),
    ('the copy of the first truth value overwrites the second', 'let c:=if b=l then 0 else aF(l,a);let d:=aN(if q=21 then 35 else 11,l,if b=l then a else b);l', 'let c:=aF(l,a);let d:=aN(if q=21 then 35 else 11,l,b);l'),
    ('one arm of a choice without a jump is computed over the other', 'let D:=aF(l,z);let t:=xD(l);let j:=xN(i,l);', 'let D:=aF(l,z);let t:=0;let j:=i;'),
    ('a test before the loop jumps to a shared exit in a function that saves no registers', 'let m0:=xlRet();', 'let m0:=xlPN(249,a9(233));'),
    ('a stored byte answers with all 64 bits', 'else if n=133 then u else xlSz(', 'else if n!=135 then u else xlSz('),
    ('a stored 32-bit word answers with all 64 bits', 'else if n=133 then u else xlSz(', 'else if n!=83 then u else xlSz('),
]

# (name, loop, most reads of a buffer's address)
FAST = [
    ('a - b with a constant of 64 bits', '''partial def f(d: Bytes, i: u64, s: u64) : u64
  requires byteLen(d) >= 64 && i <= byteLen(d) - 64
:= if i = 0 then s else
  let a := byteGet64(d, i);
  let b := byteGet64(d, i + 8);
  f(d, i - 1, Bit.add(s, Bit.and(Bit.and(Bit.sub(a, 0x0101010101010101), Bit.xor(a, 9)), Bit.and(Bit.sub(b, 0x0101010101010101), Bit.xor(b, 9)))))
#eval 1''', 1),
    ('a store in an arm of an if with a value', '''partial def f(i: u64, d: Bytes, t: MutBytes) : u64
  requires byteLen(d) >= 64 && i <= byteLen(d) - 64 && byteLen(t) = 4096
:= if i = 0 then 0 else
  let v := byteGet64(d, i);
  let o := Bit.and(v, 1016);
  let m := if v > byteGet64(t, o) then byteSet64(t, o, v) else 0;
  let n := byteSet64(t, o + 8, Bit.add(byteGet64(t, o + 8), 1));
  f(i - 1, d, t)
#eval 1''', 2),
    ('a word counter with a flag, without a jump that is hard to guess', '''partial def f(s: Bytes, i: u64, w: u64, n: u64, longest: u64, inside: bool) : u64 :=
  if i < byteLen(s) then
    (let c := byteGet(s, i);
     let space := c = 32 || c = 10;
     f(s, i + 1, if !space && !inside then Bit.add(w, 1) else w, if space then 0 else Bit.add(n, 1), if n > longest then n else longest, !space))
  else Bit.add(w, longest)
#eval 1''', 1),
    ('a loop in a function with a service that the loop does not use', '''partial def f(s: Bytes, i: u64, h: u64) : u64 uses [Io] :=
  if i < byteLen(s) then f(s, i + 1, Bit.add(Bit.mul(h, 31), byteGet(s, i))) else h
#eval 1''', 1),
]


# The first exit used to jump into the following function when the loop never
# started. Give that function a distinct result and also exercise the loop body.
# The stores return the low 8 and 32 bits of a value with both higher bits set.
WITNESS = '''partial def gate(k: u64, n: u64, s: u64) : u64 :=
  if k = 0 then 17 else
  if n = 0 then s else gate(k, n - 1, Bit.add(s, 3))
partial def next(k: u64, n: u64, s: u64) : u64 := 93
#eval gate(0, 4, 10)
#eval gate(2, 4, 10)
#eval next(2, 4, 10)
partial def writeByte(b: MutBytes, x: u64, n: u64) : u64 :=
  if n != 0 then writeByte(b, x, n - 1) else if byteLen(b) < 4 then 0 else byteSet(b, 0, x)
partial def writeWord(b: MutBytes, x: u64, n: u64) : u64 :=
  if n != 0 then writeWord(b, x, n - 1) else if byteLen(b) < 4 then 0 else byteSet32(b, 0, x)
partial def run(x: u64, wide: bool) : u64 :=
  let buf := byteBuf(8);
  let v := if wide then writeWord(byteBufMutBytes(buf), x, 1) else writeByte(byteBufMutBytes(buf), x, 1);
  let d := byteBufDrop(buf);
  v
#eval run(4294967553, false)
#eval run(4294967553, true)
'''
EXPECTED = ['17', '22', '93', '1', '257']


def witness(firec, work, op='ret', expected=EXPECTED):
    got = build_and_run(firec, WITNESS, platform.machine(), work)
    assert got == expected, f'loop exit or store: got {got}, expected {expected}'
    dis = subprocess.check_output(['objdump', '-d', '--no-show-raw-insn', '-M', 'intel', work / 'a.o'], text=True)
    edge = re.search(r'\bmov\s+eax,\s*(?:0x11|17)\s*\n\s*[0-9a-f]+:\s*(\w+)', dis)
    assert edge and edge[1] == op, f'expected {op} after loading the early result 17:\n{dis[:800]}'


def compiler(work, source):
    with open(work / 'c.o', 'wb') as o:
        subprocess.run([FIREC, '--system'], input=source.encode(), stdout=o, check=True)
    out = work / 'firec'
    subprocess.run(['/bin/sh', ROOT / 'bootstrap/link.sh', 'compiler', work / 'c.o', out], check=True, cwd=ROOT)
    return out


def fast(work):
    for name, source, most in FAST:
        with open(work / 'f.o', 'wb') as o:
            subprocess.run([FIREC], input=source.encode(), stdout=o, check=True)
        r = subprocess.run(['objdump', '-d', '--no-show-raw-insn', '-M', 'intel', work / 'f.o'], capture_output=True, text=True, check=True)
        code = []
        for line in r.stdout.splitlines():
            if re.match(r'\s+[0-9a-f]+:\t', line):
                code.append(line.split('\t')[1].strip())
                if code[-1].startswith('ret'):
                    break
        frame = [x for x in code if re.match(r'sub +rsp', x)]
        reads = [x for x in code if re.fullmatch(r'mov +\w+,QWORD PTR \[(rdi|rsi|rdx|rcx|r8|r9)\]', x)]
        assert len(code) > 8 and not frame and len(reads) <= most, f'{name}: {frame} {reads}'
        print(f'  in registers: {name} ({len(code)} instructions)')


def fuzz(firec, *more, seeds=1):
    """The first seed that notices something wrong, or the last one."""
    for seed in range(1, seeds + 1):
        r = subprocess.run([*FUZZ, '--firec', firec, '--seed', str(seed), '--batches', '60', *more], capture_output=True, text=True)
        if r.returncode:
            break
    return r.returncode, (r.stdout.splitlines() or [r.stderr])[-1]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--arm64', action='store_true', help='also run the unbroken compiler on Linux ARM64')
    a = ap.parse_args()
    if platform.machine() not in ('x86_64', 'AMD64'):
        print('NOT RUN: these rules are for the x86-64 code; the random loops run in fuzz_loops.py')
        return
    bad, got = fuzz(FIREC, *(['--arm64'] if a.arm64 else []))
    assert not bad, got
    print(got)
    parts = sorted((ROOT / 'bootstrap').glob('*.fire'), key=lambda p: p.name.encode())
    source = ''.join(l for p in parts for l in p.read_text().splitlines(True) if not l.lstrip(' \t').startswith('--'))
    with tempfile.TemporaryDirectory(prefix='fire-exits-') as d:
        work = Path(d)
        fast(work)
        prepare(platform.machine(), work)
        witness(FIREC, work)
        for name, old, new in BROKEN:
            assert source.count(old) == 1, f'{name}: the rule is not where this test expects it'
            broken = compiler(work, source.replace(old, new))
            if old == 'let m0:=xlRet();':
                # xlXt now appends a ret even with no saved registers. The
                # original fault still costs a jump, but that ret masks the
                # wrong result. Also exercise the old short epilogue, first
                # with a direct return and then with the same broken jump.
                witness(broken, work, 'jmp')
                end = 'xlRx(e3(e),i)&&xlXt()'
                assert source.count(end) == 1
                short = source.replace(end, 'xlRx(e3(e),i)&&(if ce(246)=0 then(let d:=BN(249);true)else xlXt())')
                witness(compiler(work, short), work)
                broken = compiler(work, short.replace(old, new))
                witness(broken, work, 'jmp', ['93', *EXPECTED[1:]])
            elif old == 'else if n=133 then u else xlSz(':
                wrong = EXPECTED.copy()
                wrong[3 if 'n!=135' in new else 4] = '4294967553'
                witness(broken, work, expected=wrong)
            bad, got = fuzz(broken, '--first', seeds=12)
            assert bad and 'wrong' in got, f'{name}: not noticed ({got})'
            print(f'  noticed: {name} ({got})', flush=True)


if __name__ == '__main__':
    main()
