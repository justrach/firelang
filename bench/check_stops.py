#!/usr/bin/env python3
"""--checked: what Fire cannot prove is tested when the program runs.

Each function below does one operation that is only right for some inputs. Built with --checked it has to give the
value where there is one, and to end with status 101 and a message with the place where there is none. Without the
option the compiler refuses the function, or a name of the library gives 0. fuzz_checks.py does the same with random
programs; this has one of every kind, with its message.

The conditions and the register code of a stop are proved for a small model in proofs/Stops.lean. --broken breaks each
of these rules in a copy of the compiler, and the random programs must notice.

usage: check_stops.py [--arm64] [--windows] [--broken]
"""
import argparse
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bench'))
from fuzz_loops import TARGETS, WINE, prepare   # noqa: E402

FIREC = ROOT / '.fire-build/firec'
M = 2**64 - 1
# (function f(s, p, q), what the compiler says without --checked or None, column of the place,
#  (s, p, q, value or message) ...)
CASES = [
    ('p + q', 'cannot prove addition fits u64', '+',
     ('', M - 1, 1, M), ('', M, 1, f'{M} + 1 does not fit into 64 bits')),
    ('p - q', 'cannot prove subtraction stays nonnegative', '-',
     ('', 5, 5, 0), ('', 5, 6, '5 - 6 would be negative')),
    ('p * q', 'cannot prove multiplication fits u64', '*',
     ('', 2**32, 2**32 - 1, 2**64 - 2**32), ('', 0, M, 0), ('', M, 0, 0), ('', 1, M, M),
     ('', 2**32, 2**32, '4294967296 * 4294967296 does not fit into 64 bits'), ('', 3, M, f'3 * {M} does not fit into 64 bits')),
    ('p * 10', 'cannot prove multiplication fits u64', '*',
     ('', M // 10, 0, M // 10 * 10), ('', M // 10 + 1, 0, f'{M // 10 + 1} * 10 does not fit into 64 bits')),
    ('p / q', 'cannot prove divisor is nonzero', '/', ('', 7, 2, 3), ('', 7, 0, 'division by zero')),
    ('p % q', 'cannot prove divisor is nonzero', '%', ('', 7, 4, 3), ('', 0, 0, 'division by zero')),
    ('p << q', 'cannot prove shift amount < 64', '<<', ('', 1, 63, 2**63), ('', 1, 64, 'a shift by 64, more than 63')),
    ('p >> q', 'cannot prove shift amount < 64', '>>', ('', 8, 3, 1), ('', 8, M, f'a shift by {M}, more than 63')),
    ('s[p]', 'cannot prove byte slice index < length', '[',
     ('ab', 1, 0, 98), ('ab', 2, 0, 'index 2 is outside, the length is 2'), ('', 0, 0, 'index 0 is outside, the length is 0')),
    ('len(s[p..q])', 'cannot prove byteBufSlice bounds', '[',
     ('abc', 1, 3, 2), ('abc', 3, 3, 0), ('abc', 1, 4, '[1..4] is outside, the length is 3'),
     ('abc', 2, 1, '[2..1] ends before it begins')),
    ('byteGet64(s, p)', 'cannot prove byte slice 64-bit offset in bounds', 'byteGet64',
     ('abcdefghi', 1, 0, int.from_bytes(b'bcdefghi', 'little')), ('abcdefghi', 2, 0, 'index 2 is outside, the length is 9'),
     ('abc', 0, 0, 'index 0 is outside, the length is 3')),
    ('byteGet32(s, p)', 'cannot prove byte slice 32-bit offset in bounds', 'byteGet32',
     ('abcde', 1, 0, int.from_bytes(b'bcde', 'little')), ('abcde', M, 0, f'index {M} is outside, the length is 5')),
    ('{ let b := byteBuf(4); set(b, p, 7); b[q] }', 'cannot prove ByteBuf index < length', 'set',
     ('', 3, 3, 7), ('', 4, 0, 'index 4 is outside, the length is 4')),
    ('{ let b := byteBuf(4); b[q] }', 'cannot prove ByteBuf index < length', 'b[',
     ('', 0, 3, 0), ('', 0, 4, 'index 4 is outside, the length is 4')),
    ('{ let b := byteBuf(20); byteBufSet64(b, p, 7); byteGet64(b, 8) }', 'cannot prove ByteBuf 64-bit word index in bounds', 'byteBufSet64',
     ('', 1, 0, 7), ('', 2, 0, 'index 2 is outside, the length is 2'), ('', 2**61, 0, f'index {2**61} is outside, the length is 2')),
    ('{ let b := byteBuf(4); byteBufTrunc(b, p); len(b) }', 'cannot prove byteBufTrunc length <= len', 'byteBufTrunc',
     ('', 4, 0, 4), ('', 5, 0, '[0..5] is outside, the length is 4')),
    ('{ let b := byteBuf(4); byteBufCopy(b, p, s, 1, q); at(b, 3) }', 'cannot prove byteBufCopy bounds', 'byteBufCopy',
     ('xyz', 2, 2, 122), ('xyz', 4, 0, 0), ('xyz', 3, 2, 'a copy of 2 bytes at 3 is outside, the length is 4'),
     ('xyz', 0, 3, 'a copy of 3 bytes at 1 is outside, the length is 3'), ('', 0, 0, 'a copy of 0 bytes at 1 is outside, the length is 0')),
    ('{ let b := buffer(3); set(b, p, 9); get(b, 2) }', 'cannot prove buffer index < length', 'set',
     ('', 2, 0, 9), ('', 3, 0, 'index 3 is outside, the length is 3')),
    ('{ let b := buffer(3); get(b, p) }', 'cannot prove buffer index < length', 'get',
     ('', 2, 0, 0), ('', M, 0, f'index {M} is outside, the length is 3')),
    ('{ let b := parFor(buffer(4), 2, worker, p); get(b, 2) }', 'cannot prove atomic index < len(counters)', None,
     ('', 2, 0, 1), ('', 1, 0, 0), ('', 5, 0, 'index 5 is outside, the length is 4')),
    ('half(p, q)', 'cannot prove call requirement', 'half',
     ('', 8, 4, 4), ('', 8, 3, 'this call has a requirement that does not hold'), ('', 3, 4, 'this call has a requirement that does not hold')),
    # Without the option these build, and give 0 or change nothing. Here stands the value that they give then.
    ('at(s, p)', 0, 'at', ('ab', 1, 0, 98), ('ab', 2, 0, 'the index is outside, or the list is empty')),
    ('item(s, p)', 0, 'item', ('abcdefgh', 0, 0, int.from_bytes(b'abcdefgh', 'little')), ('abcdefgh', 1, 0, 'the index is outside, or the list is empty')),
    ('last(s)', 0, 'last', ('abcdefgh', 0, 0, int.from_bytes(b'abcdefgh', 'little')), ('abcdefg', 0, 0, 'the index is outside, or the list is empty')),
    ('{ let b := byteBuf(2); setAt(b, p, 5); 1 + at(b, 1) }', 1, 'setAt', ('', 1, 0, 6), ('', 2, 0, 'the index is outside, or the list is empty')),
    ('{ let b := byteBuf(16); setItem(b, p, 5); 1 +% item(b, 1) }', 1, 'setItem', ('', 1, 0, 6), ('', 2, 0, 'the index is outside, or the list is empty')),
    ('{ let b := byteBuf(0); if p > 0 { push64(b, 3); } pop(b); len(b) }', 0, 'pop', ('', 1, 0, 0), ('', 0, 0, 'the index is outside, or the list is empty')),
    ('{ let x := p; x += q; x }', 1, '+=', ('', M - 1, 1, M), ('', M, 2, f'{M} + 2 does not fit into 64 bits')),
    ('{ let x := p; x -= q; x }', M, '-=', ('', 2, 2, 0), ('', 2, 3, '2 - 3 would be negative')),
    ('{ let x := p; x *= q; x }', 0, '*=', ('', 2, 2, 4), ('', 2**63, 2, f'{2**63} * 2 does not fit into 64 bits')),
    # In every build.
    ('atOr(s, p, 9)', None, None, ('ab', 1, 0, 98), ('ab', 2, 0, 9)),
    ('itemOr(s, p, 9)', None, None, ('abcdefgh', 0, 0, int.from_bytes(b'abcdefgh', 'little')), ('abcdefgh', 1, 0, 9)),
    ('{ let x := p; x +%= q; x }', None, None, ('', M, 2, 1)),
    ('{ let x := p; x -%= q; x }', None, None, ('', 2, 3, M)),
    ('{ let x := p; x *%= q; x }', None, None, ('', 2**63, 3, 2**63)),
    # Where the operation is not reached, nothing is tested; and the first wrong one stops the program.
    ('if p < len(s) && s[p] = 97 then 1 else 0', None, None, ('a', 0, 0, 1), ('a', 5, 0, 0)),
    ('if q = 0 || p / q > 1 then 1 else 0', None, None, ('', 5, 0, 1), ('', 5, 5, 0)),
    ('if q > 1 && p - q > 1 then 1 else 0', 'cannot prove subtraction stays nonnegative', '-', ('', 0, 1, 0), ('', 5, 2, 1), ('', 0, 2, '0 - 2 would be negative')),
    ('(p - q) * (p + q)', 'cannot prove', '-', ('', 3, 2, 5), ('', 1, M, f'1 - {M} would be negative')),
    ('{ let t := 0; for i in 0..p { t = t *% 3 +% s[i]; } t }', 'cannot prove byte slice index < length', '[',
     ('ab', 2, 0, 97 * 3 + 98), ('ab', 3, 0, 'index 2 is outside, the length is 2')),
    ('{ let i := p; while s[i] != 97 { i += 1; } i }', 'cannot prove byte slice index < length', '[',
     ('bba', 0, 0, 2), ('bbb', 1, 0, 'index 3 is outside, the length is 3')),
    ('{ let t := 1; for i in 0..p { t = t * 10; } t }', 'cannot prove multiplication fits u64', '*',
     ('', 19, 0, 10**19), ('', 20, 0, f'{10**19} * 10 does not fit into 64 bits')),
    ('{ let b := byteBuf(0); for i in 0..p { push64(b, i); } item(b, q) }', 0, 'item',
     ('', 100, 99, 99), ('', 100, 100, 'the index is outside, or the list is empty')),
]
# (name, code, broken code, options of fuzz_checks.py that notice it)
BROKEN = [
    ('a sum of x and 0 stops the program', 'bX(17,rcVa(z),q)', 'bX(18,rcVa(z),q)'),
    ('a product is only tested if both factors are large', 'rcWr(137,bN(x),bN(y))', 'rcWr(136,bN(x),bN(y))'),
    ('8 bytes behind the end of a short text are inside', 'bX(22,bX(17,bN(m),cB(t,w)),bX(19,bN(x),rcWr(143,bN(m),cB(t,w))))', 'bX(19,bN(x),rcWr(143,bN(m),cB(t,w)))', '--lists'),
    ('one arm that ends the program is enough to need no registers behind it', 'k=8 then stNr(e3(e),n)&&stNr(e4(e),n)', 'k=8 then stNr(e3(e),n)||stNr(e4(e),n)'),
    ('code that was taken back leaves its calls in the list', 'xDr(204,2,p)*0+xDr(379,5,p)*0+', ''),
    ('a jump out of the moved code goes to its old place', 'let a:=aw(m,p)+xlFj(e3(E),p,m+4)+', 'let a:=aw(m,p)+'),
    ('the flags of another sum answer for this one', 'g=17&&ce(378)=142&&xlWf(c,d)', 'g=17&&ce(378)=142'),
    ('the flags of an earlier operation answer for this one', '(if o=144 then 0 else xFs(h,if o=143&&x then 0 else o))', '0'),
]
LIB = '''def half(a: u64, b: u64): u64 requires b = 4 && a > 4 := a - b
def worker(i: u64, c: Atomics, k: u64): u64 uses [Atomic] := atomicAdd(c, i *% k, 1)
'''
WORKER = LIB.splitlines()[1]
FIRST = LIB.count('\n') + 1


def program(cases):
    lib = LIB if any('worker' in c[0] for c in cases) else LIB.replace(WORKER, '')
    src = lib + ''.join(f'def f{k}(s: Bytes, p: u64, q: u64): u64{" uses [Atomic]" if "parFor" in c[0] else ""} := {c[0]}\n' for k, c in enumerate(cases))
    arms = ''.join(f'  if k = {k} {{ return print(f"{{f{k}(s, p, q)}}\\n"); }}\n' for k in range(len(cases)))
    return src + '''def main(): u64 uses [Io, Cli, Atomic] := {
  if Cli.argc() < 5 { return 9; }
  let k := number(Cli.arg(1), 0);
  let s := Cli.arg(2);
  let p := number(Cli.arg(3), 0);
  let q := number(Cli.arg(4), 0);
''' + arms + '  8\n}\n'


def build(target, tmp, source, out, *option):
    flags, cc, libs, _, shims = TARGETS[target]
    text = source + '\n#std\n' + (ROOT / 'std/std.fire').read_text()
    p = subprocess.run([FIREC, *flags, *option], input=text.encode(), capture_output=True)
    if p.returncode:
        return p.stderr.decode()
    (tmp / 'a.o').write_bytes(p.stdout)
    subprocess.run([*cc, tmp / 'a.o', *(tmp / f'{n}-{target}.o' for n in shims), *libs, '-o', out], check=True, capture_output=True)
    return None


def check(target, tmp, option, cases):
    exe = tmp / f'{target}{option}.exe'
    err = build(target, tmp, program(cases), exe, *([option] if option else []))
    assert not err, f'{target} {option}: {err}'
    runner = TARGETS[target][3]
    runner = [*WINE, f'WINEPREFIX={tmp}/wine', 'wine'] if runner is WINE else runner
    runs = 0
    for k, (body, _, mark, *inputs) in enumerate(cases):
        column = len(f'def f{k}(s: Bytes, p: u64, q: u64): u64 := ') + 1 + (body.index(mark) if mark else 0)
        for s, p, q, want in inputs:
            r = subprocess.run([*runner, exe, str(k), s, str(p), str(q)], capture_output=True, text=True, errors='replace', timeout=30)
            if isinstance(want, int):
                good = r.returncode == 0 and r.stdout.strip() == str(want)
            else:
                first = (r.stderr.splitlines() or [''])[0]
                good = r.returncode == 101 and not r.stdout and first.startswith(f'stopped at line {2 if "worker" in body else FIRST + k}, column ') and first.endswith(': ' + want)
                if good and option == '--checked':
                    got = int(first.split('column ')[1].split(':')[0])
                    good = column <= got <= column + 2 or any(x in body for x in ('len(', '(p - q)', 'worker'))
            assert good, f'{target} {option}: {body} for {s!r}, {p}, {q}: want {want}, got {r.returncode} {r.stdout.strip()} {r.stderr.strip()}'
            runs += 1
    return runs


def broken(tmp):
    parts = sorted((ROOT / 'bootstrap').glob('*.fire'), key=lambda p: p.name.encode())
    source = ''.join(l for p in parts for l in p.read_text().splitlines(True) if not l.lstrip(' \t').startswith('--'))
    for name, old, new, *option in BROKEN:
        assert source.count(old) == 1, f'{name}: the rule is not where this test expects it'
        (tmp / 'c.fire').write_text(source.replace(old, new))
        with open(tmp / 'c.fire') as i, open(tmp / 'c.o', 'wb') as o:
            subprocess.run([FIREC, '--system'], stdin=i, stdout=o, check=True)
        subprocess.run(['/bin/sh', ROOT / 'bootstrap/link.sh', 'compiler', tmp / 'c.o', tmp / 'firec'], check=True, cwd=ROOT)
        for seed in range(1, 7):
            r = subprocess.run([sys.executable, '-B', ROOT / 'bench/fuzz_checks.py', '--firec', tmp / 'firec', '--seed', str(seed),
                                '--count', '400', '--first', *option], capture_output=True, text=True)
            if r.returncode:
                break
        assert r.returncode == 1 and 'FAIL' in r.stdout, f'{name}: not noticed ({r.stdout[-300:]}{r.stderr[-300:]})'
        print(f'  noticed: {name} (seed {seed})', flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--arm64', action='store_true', help='also run the Linux ARM64 code under qemu-aarch64')
    ap.add_argument('--windows', action='store_true', help='also run the Windows x64 code under wine')
    ap.add_argument('--broken', action='store_true', help='also break the rules in a copy of the compiler (x86-64)')
    a = ap.parse_args()
    here = platform.machine()
    with tempfile.TemporaryDirectory(prefix='fire-stops-') as d:
        tmp = Path(d)
        for target in [here] + ['arm64'] * a.arm64 + ['windows'] * a.windows:
            prepare(target, tmp)
            for option in ('--checked', '--tested'):
                print(f'  {target} {option}: {check(target, tmp, option, CASES)} runs')
        # Without the option: refused with the same message, or the library's 0.
        refused = [c for c in CASES if isinstance(c[1], str)]
        for c in refused:
            err = build(here, tmp, program([c]), tmp / 'x')
            assert err and c[1] in err, f'{c[0]}: {err}'
        free = [(b, None, None, *((s, p, q, w if isinstance(w, int) else without) for s, p, q, w in inputs))
                for b, without, _, *inputs in CASES if not isinstance(without, str)]
        print(f'  without the option: {len(refused)} functions refused, {check(here, tmp, "", free)} runs of the others')

        # The driver.
        f = tmp / 'main.fire'
        f.write_text('def f(s: Bytes, i: u64): u64 := s[i]\ndef main(): u64 uses [Io, Cli] := print(f"{f("abc", if Cli.argc() > 1 then 5 else 2)}\\n")\n')
        run = lambda *x: subprocess.run([ROOT / 'firec', *x], capture_output=True, text=True, cwd=tmp)  # noqa: E731
        r = run('run', f)
        assert r.returncode and 'main.fire:1:34: cannot prove byte slice index < length' in r.stderr and 'fire run --checked FILE' in r.stderr, r
        r = run('build', '--checked', f, '-o', tmp / 'p')
        assert not r.returncode and 'so the program tests 1 place when it runs' in r.stderr, r
        r = subprocess.run([tmp / 'p'], capture_output=True, text=True)
        assert (r.returncode, r.stdout) == (0, '99\n'), r
        r = subprocess.run([tmp / 'p', 'x'], capture_output=True, text=True)
        assert (r.returncode, r.stdout, r.stderr) == (101, '', 'stopped at line 1, column 34: index 5 is outside, the length is 3\n'), r
        assert run('check', f).returncode, 'fire check accepts a missing proof'
        assert run('check', '--checked', f).returncode and run('build', '--checked', '--lib', 'f', f, '-o', tmp / 'q.o').returncode
        f.write_text('def f(x: u64): u64 := x + 1\ntheorem t(x: u64) : f(x) > x := by decide\ndef main(): u64 := f(2)\n')
        r = run('build', '--checked', f, '-o', tmp / 'q')
        assert r.returncode and 'cannot prove' in r.stderr, f'--checked accepts a wrong theorem: {r}'
        f.write_text('def f(x: u64): u64 ensures result > x := x +% 1\ndef main(): u64 := f(2)\n')
        r = run('build', '--checked', f, '-o', tmp / 'q')
        assert r.returncode and 'cannot prove postcondition' in r.stderr, f'--checked accepts a wrong contract: {r}'
        print('  driver: option, note, message, status, contracts and theorems')
        if a.broken and here == 'x86_64':
            broken(tmp)


if __name__ == '__main__':
    main()
