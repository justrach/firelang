#!/usr/bin/env python3
"""Check loops with `decreases`: definitions that end and keep their `ensures`.

  programs  right ones pass and compute the right value; wrong ones fail with the right message.
  faults    compilers with one broken rule each. A false program below must expose it.
  random    loops with random measures and postconditions. Whatever the compiler proves,
            Python then runs, exactly: the loop must end and keep every postcondition.
  portable  the same programs and some of the random loops in the Python checker.
  closed    random programs without inputs over buffers, slices, loops and contracts. Each is
            run first. Then the compiler must refuse to prove any other result.
  guarded   random calls that only a guard allows. Nothing about the inputs follows from them.

Run it after bootstrap/build.sh. For a longer search use --count 5000 --seed N.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading

from check_call_promises import REJECT as CALL_REJECT

ROOT = Path(__file__).resolve().parents[1]
MAX = 2**64 - 1


def compile_fire(compiler, source, *mode):
    r = subprocess.run([str(compiler), *mode], input=source.encode(), capture_output=True, timeout=120)
    return r.returncode, r.stdout, r.stderr.decode('utf-8', 'replace').strip()


def sources():
    """The bootstrap source as build.sh compiles it, without comments."""
    return ''.join(line for f in sorted((ROOT / 'bootstrap').glob('*.fire'))
                   for line in f.read_text().splitlines(True) if not re.match(r'[ \t]*--', line))


def build(job):
    """Compile the bootstrap source with one replacement and link it."""
    compiler, source, work, name, old, new = job
    if source.count(old) != 1:
        raise SystemExit(f'{name}: expected one {old!r} in bootstrap, found {source.count(old)}')
    code, obj, error = compile_fire(compiler, source.replace(old, new), '--system')
    if code:
        raise SystemExit(f'{name}: {error}')
    path = work / re.sub(r'\W+', '-', name)
    path.with_suffix('.o').write_bytes(obj)
    subprocess.run(['sh', str(ROOT / 'bootstrap/link.sh'), 'compiler', str(path.with_suffix('.o')), str(path)], check=True)
    return path

LOW = 'def low(n: u64) : u64\n  ensures result <= 9\n  decreases n\n:= if n < 10 then n else low(n / 10)\n'
# h may only be called below 10, and says so. That must not leak out of a branch.
SMALL = 'def h(x: u64) : u64\n  requires x < 10\n  ensures x < 10\n  decreases x\n:= if x = 0 then 0 else h(x - 1)\n'
XOR = 'def f(b: MutBytes, x: u64) : u64\n  ensures result = Bit.xor(x, x)\n:= 0\n'
TOUCH = 'def touch(s: MutBytes) : u64 := 0\n'
# Changes a buffer of its own, so its result is unknown to callers: 1 for 5, and 4 for 1000.
WIDTH = '''def width(x: u64) : u64
  ensures result <= 100
:= let b := byteBuf(0); let r := Float.format(Float.fromU64(x), lit("%.0f"), mutBuf(b)); let n := byteBufLen(b); if n > 100 then 100 else n
'''
SUM = ' + '.join(f'low(x + {i})' for i in range(40))
# Use the published example so the theorem and the mutant stay in sync.
MAXIMUM = (ROOT / 'examples/maximum_byte.fire').read_text()
# The meaning of a count, one step at a time, and a loop that computes it.
STEP = 'if i = byteLen(b) then 0 else (if byteGet(b, i) > m then 1 else 0) + above(b, i + 1, m)'
ABOVE = ('def above(b: Bytes, i: u64, m: u64) : u64\n  requires i <= byteLen(b)\n  ensures result <= byteLen(b) - i\n'
         f'  ensures result = {STEP}\n  decreases byteLen(b) - i\n:= {STEP}\n'
         'def count(b: Bytes, i: u64, m: u64, n: u64) : u64\n  requires i <= byteLen(b) && n <= i\n  ensures result = n + above(b, i, m)\n  decreases byteLen(b) - i\n'
         ':= if i = byteLen(b) then n else count(b, i + 1, m, if byteGet(b, i) > m then n + 1 else n)\n')
BYTES = '  requires i <= byteLen(b)\n  ensures result <= byteLen(b)\n  ensures result = byteLen(b) || byteGet(b, result) = x\n  decreases byteLen(b) - i\n'
ROOT_OF = ('def root(lo: u64, hi: u64, n: u64) : u64\n  requires lo < hi && hi <= 4294967296\n'
           '  requires lo * lo <= n && (hi = 4294967296 || n < hi * hi)\n  ensures lo <= result && result < hi\n  ensures result * result <= n\n'
           '  ensures result = 4294967295 || n < (result + 1) * (result + 1)\n  decreases hi - lo\n'
           ':= if lo + 1 = hi then lo else\n  let m := lo + (hi - lo) / 2;\n  if m * m <= n then root(m, hi, n) else root(lo, m, n)\n')


def loop(contract, body, params='n: u64', result='u64'):
    return f'def f({params}) : {result}\n  {contract}\n:= {body}\n'


# (program, the value that its evaluation prints)
RIGHT = {
    'digit': (LOW + '#eval low(98765)\n', '9'),
    'square root': (ROOT_OF + 'def isqrt(n: u64) : u64\n  ensures result * result <= n\n:= root(0, 4294967296, n)\n#eval isqrt(99999999)\n', '9999'),
    'greatest common divisor': (loop('requires a > 0\n  ensures 0 < result && (result <= a || result <= b)\n  decreases b',
                                     'if b = 0 then a else f(b, a % b)', 'a: u64, b: u64') + '#eval f(48, 18)\n', '6'),
    'a theorem uses it': (LOW + 'theorem t(x: u64) : low(x) * 2 < 20 := by decide\n#eval low(7)\n', '7'),
    'let inside a branch': (LOW + 'def g(x: u64, y: u64) : u64\n  ensures result <= 109\n'
                            ':= let a := if x > y then (let z := x - y; low(z)) else 100; a + low(y)\n#eval g(123, 45)\n', '11'),
    'and, or': (LOW + 'def g(x: u64) : u64\n  ensures result <= 19\n:= if x > 5 && low(x) < 5 || x = 3 then low(x) + 10 else 0\n#eval g(31)\n', '13'),
    'local array': (LOW + 'def g(x: u64) : u64\n  ensures result <= 27\n'
                    ':= if x = 0 then 0 else let a := [low(x), low(x + 0), 9]; get(a, 0) + get(a, 1) + get(a, 2)\n#eval g(1234)\n', '11'),
    'through a caller': (LOW + 'def g(x: u64) : u64\n  ensures result <= 10\n:= low(x) + 1\ntheorem t(x: u64) : x < 5 -> g(x) <= 10 := by decide\n#eval g(5)\n', '6'),
    'natural numbers': (loop('requires a >= 1\n  ensures result >= a\n  decreases n', 'if n = 0 then a else f(n - 1, a * n)', 'n: nat, a: nat', 'nat')
                        + '#eval f(25, 1)\n', '15511210043330985984000000'),
    'refined result': ('type Digit := u64 where self < 10\n' + loop('decreases n', 'if n < 10 then n else f(n / 10)', result='Digit')
                       + 'def g(n: u64) : u64\n  ensures result <= 18\n:= f(n) + f(n + 0)\n#eval g(98765)\n', '18'),
    'two calls': (loop('requires n <= 90\n  ensures result <= 1\n  decreases n', 'if n < 2 then n else f(n - 1) * f(n - 2)') + '#eval f(20)\n', '0'),
    'no postcondition': (loop('decreases n', 'if n = 0 then 7 else f(n - 1)') + 'def g(n: u64) : u64 := f(n) / 2\n#eval g(1000000)\n', '3'),
    'grows a buffer': ('def pad(b: ByteBuf, n: u64) : ByteBuf\n  requires n <= 1000 && byteBufLen(b) <= 1000000 - n\n  ensures byteBufLen(result) <= 1000000\n'
                       '  decreases n\n:= if n = 0 then b else pad(byteBufPush(b, 32), n - 1)\n'
                       'def g(n: u64) : u64\n  requires n <= 1000\n  ensures result <= 1000001\n:= let b := pad(byteBuf(0), n); byteBufLen(b) + 1\n#eval g(30)\n', '31'),
    'uses a service': (loop('ensures result = 0\n  decreases n', 'if n = 0 then 0 else let a := printWord(n); f(n - 1)').replace(': u64\n', ': u64 uses [Console.Write]\n', 1)
                       + '#eval f(2)\n', '0'),
    'the word is not reserved': ('def decreases(decreases: u64) : u64\n  ensures result = decreases\n:= decreases\n#eval decreases(4)\n', '4'),
    'mentions itself': (loop('requires n <= 10\n  ensures result = n && (n = 0 || f(n - 1) = n - 1)\n  decreases n', 'if n = 0 then 0 else f(n - 1) + 1')
                        + 'def g() : u64\n  ensures result = 1\n:= f(4) - f(3)\n#eval g()\n', '1'),
    'largest byte before the end': (MAXIMUM, '122'),
    'says exactly what it computes': (ABOVE + '#eval count(lit("a!b?c"), 0, 64, 0)\n', '3'),
    'many results': (LOW + f'def g(x: u64) : u64\n  requires x <= 1000\n  ensures result <= 360\n:= {SUM}\n#eval g(990)\n', '120'),
    'buffer that changes in a branch': (LOW + TOUCH + '''def g(n: u64) : u64
  ensures result <= 27
:= let b := byteBuf(8);
  let r := if n = 0 then 0 else (
    let q := if n > 5 then (let u := touch(byteBufMutBytes(b)); low(byteBufLen(b))) else (let v := touch(byteBufMutBytes(b)); low(byteBufLen(b) + n));
    q + low(byteBufLen(b) + q));
  r + low(byteBufLen(b))
#eval g(9)
''', '17'),
    'calls code that changes a buffer': (WIDTH + '''theorem t(x: u64) : width(x) <= 100 := by decide
def g(x: u64) : u64
  ensures result <= 200
  decreases x
:= if x > 5 then (let k := width(x); k + width(x + 0)) else if x = 0 || width(x) > 1 then 0 else g(x - 1)
#eval g(1000)
''', '8'),
    'search': ('def f(b: Bytes, i: u64, x: u64) : u64\n' + BYTES + ':= if i = byteLen(b) then i else if byteGet(b, i) = x then i else f(b, i + 1, x)\n#eval 1\n', '1'),
    'writes a slice': (loop('requires i <= byteLen(b) && x < 256\n  ensures result = byteLen(b)\n  decreases byteLen(b) - i',
                            'if i = byteLen(b) then i else let w := byteSet(b, i, x); f(b, i + 1, x)', 'b: MutBytes, i: u64, x: u64')
                       + 'def g(b: MutBytes) : u64\n  ensures result <= byteLen(b)\n:= f(b, 0, 7)\n#eval 1\n', '1'),
}

ID = 'def id(b: MutBytes, x: u64) : u64\n  ensures result = x\n:= x\n'  # Callers do not know its body.
MEASURE, POST, CALL = 'cannot prove that the measure gets smaller', 'cannot prove postcondition', 'cannot prove call requirement'
WRONG = {
    'never ends': (loop('ensures result = 7\n  decreases n', 'f(n)'), MEASURE),
    'counts away': (loop('requires i <= n\n  ensures result = 7\n  decreases i', 'if i = n then 7 else f(i + 1, n)', 'i: u64, n: u64'), MEASURE),
    'measure stops at zero': (loop('ensures result = 7\n  decreases n', 'if n = 5 then 7 else f(n - 1)', 'n: nat', 'nat'), MEASURE),
    'one call does not shrink': (loop('requires n <= 90\n  decreases n', 'if n < 2 then n else f(n - 1) / 2 + f(n) / 2'), MEASURE),
    'measure may wrap': (loop('decreases n - 1', 'if n = 0 then 0 else f(n - 1)'), 'cannot prove subtraction stays nonnegative'),
    'wrong last step': (loop('requires i <= n && n < 1000 && a <= 1000000 && a * 2 = i * (i + 1)\n  ensures result * 2 = n * (n + 1)\n  decreases n - i',
                             'if i = n then a else f(i + 1, n, a + i)', 'i: u64, n: u64, a: u64'), CALL),
    'wrong promise': (LOW.replace('<= 9', '<= 8'), POST),
    'leaks out of if': (SMALL + 'def g(x: u64) : u64\n  ensures x < 10\n:= if x < 10 then h(x) else 0\n', POST),
    'leaks out of or': (SMALL + 'def g(x: u64) : u64\n  ensures x < 10\n:= if x >= 10 || h(x) = 0 then 1 else 2\n', POST),
    'leaks out of and': (SMALL + 'def g(x: u64) : u64\n  ensures x < 10\n:= if x < 10 && h(x) = 0 then 1 else 2\n', POST),
    'leaks out of implies': (SMALL + 'def g(x: u64) : u64\n  ensures x < 10\n:= if x > 3 then (if (x < 10 -> h(x) = 0) then 1 else 2) else 0\n', POST),
    'arithmetic behind a guard': (LOW + 'def dec(x: u64) : u64\n  requires x >= 1\n  ensures result < x\n:= let d := low(x); x - 1\n'
                                  'def g(x: u64) : u64\n  ensures x >= 1\n:= if x >= 1 then dec(x) else 0\n', POST),
    'two unknowns in a promise': (ID + 'def f(b: MutBytes, x: u64) : u64\n  ensures id(b, x) = x && id(b, 0) = 0\n:= x\n'
                                  'def g(b: MutBytes) : u64\n  ensures false\n:= let a := f(b, 0); f(b, 1)\n', POST),
    'bit operations in all': ('def odd(x: u64) : bool := Bit.xor(x, x) = 1\ndef g(b: View) : u64\n  requires len(b) > 0 && all(b, odd)\n  ensures false\n:= 0\n',
                              'no input satisfies these requirements'),
    # Both errors preserve the byte range. The equation for the maximum must catch them.
    'updates on a smaller byte': (MAXIMUM.replace('if s[i] > m', 'if s[i] < m'), POST),
    'drops the final maximum': (MAXIMUM.replace('then m else biggest', 'then 0 else biggest'), POST),
    'computes something else': (ABOVE.replace('byteGet(b, i) > m then n + 1', 'byteGet(b, i) >= m then n + 1'), POST),
    'promise before the call is checked': (loop('ensures n < n\n  decreases n', 'f(n)'), MEASURE),
    'mentions itself, not smaller': (loop('ensures result <= f(n)\n  decreases n', 'if n = 0 then 5 else f(n - 1)'), MEASURE),
    'bit operations in a promise': (XOR + 'def g(b: MutBytes, x: u64) : u64\n  requires x = 1 && f(b, x) = 1\n  ensures false\n:= 0\n', POST),
    'unknown that depends on the result': (ID + '''def f(b: MutBytes, x: u64) : u64
  requires byteLen(b) > 0
  ensures id(b, result) = result
:= byteGet(b, 0)
def g(b: MutBytes) : u64
  requires byteLen(b) > 0
  ensures result = 0
:= let a := f(b, 0); let w := byteSet(b, 0, 1); let c := f(b, 0); if a = c then 0 else 1
''', POST),
    'two results of code that changes a buffer': (WIDTH + 'def g() : u64\n  ensures result = 0\n:= let a := width(5); let c := width(1000); if a = c then 0 else 1\n', POST),
    'a buffer that was changed': (TOUCH.replace(':= 0', '\n  requires byteLen(s) > 0\n:= byteSet(s, 0, 1)') + 'def g() : u64\n  ensures result = 0\n:= let b := byteBuf(4); let x := byteBufGet(b, 0); '
                                  'let w := touch(byteBufMutBytes(b)); if byteBufGet(b, 0) = x then 0 else 1\n', POST),
    'impossible requirement': (LOW + 'def g(x: u64) : u64\n  requires low(x) > 9\n  ensures false\n:= 1\n', 'no input satisfies these requirements'),
    'buffer that changed': (loop('requires n <= 9 && byteBufLen(b) <= 99 - n\n  ensures byteBufLen(b) = 5\n  decreases n',
                                 'if n = 0 then b else f(byteBufPush(b, 32), n - 1)', 'b: ByteBuf, n: u64', 'ByteBuf'), POST),
    'unknown in a promise': (ID + 'def f(b: MutBytes, x: u64) : u64\n  ensures id(b, x) = x\n:= x\n'
                             'def g(b: MutBytes) : u64\n  ensures false\n:= let a := f(b, 0); f(b, 1)\n', POST),
    'unknown in a measure': (ID + loop('ensures false\n  decreases if id(b, x) = x then 1 else 0', 'f(b, if x = 0 then 1 else 0)', 'b: MutBytes, x: u64'), MEASURE),
    'unknown in a requirement': (ID + loop('requires id(b, x) = 5\n  decreases n', 'if n = 0 then x else f(b, 6, n - 1)', 'b: MutBytes, x: u64, n: u64'), CALL),
    'buffer that changes later': ('def f(b: ByteBuf) : u64\n  ensures result = 0 || byteBufLen(b) > 0\n  decreases 0\n'
                                  ':= let k := Float.format(Float.fromU64(5), lit("%.0f"), mutBuf(b)); if byteBufLen(b) > 0 then 1 else 0\n'
                                  'def g() : u64\n  ensures result = 0\n:= f(byteBuf(0))\n', POST),
    'requires itself': (loop('requires f(n) = 1\n  ensures result = 7\n  decreases n', 'f(n)'), 'unknown function `f`'),
    'measures itself': (loop('ensures result = 7\n  decreases f(n)', 'f(n)'), 'unknown function `f`'),
    'no measure': (loop('ensures result = 7', 'f(n)') + 'theorem t(n: u64) : f(n) = 7 := by decide\n', 'a theorem, a contract or a package cannot call'),
    'calls partial code': ('partial def p(n: u64) : u64 := p(n)\n' + loop('decreases n', 'if n = 0 then p(1) else f(n - 1)'),
                           'a definition with decreases cannot call partial code'),
    'partial': ('partial ' + loop('ensures result = 7', 'f(n)') + 'theorem t(n: u64) : f(n) = 7 := by decide\n', 'a theorem, a contract or a package cannot call'),
    'partial with a measure': ('partial ' + loop('decreases n', 'f(n)'), "decreases needs a total def"),
    'worker bypass': (loop('decreases n', 'parSum(n, f)'), 'a parallel worker takes'),
    'mutual': (loop('decreases n', 'g(n)') + 'def g(n: u64) : u64 := f(n)\n', 'mutual recursion with decreases'),
    'partial via helper': ('partial def p(x: u64) : u64 := p(x)\ndef g(n: u64) : u64 := p(n)\n' + loop('decreases n', 'g(n)'), 'cannot call partial code'),
    'two measures': (loop('decreases n, n', 'f(n)'), "decreases takes one number"),
    'requires last': (loop('decreases n\n  requires n > 0', 'f(n)'), "'requires' must come before 'ensures'"),
    'truth value': (loop('decreases n = 0', 'if n = 0 then 7 else f(n - 1)'), 'decreases needs a u64 or a nat'),
    'solver option that crashed Z3': (loop('requires n <= 10 && i <= n && a <= n && a + i <= n\n  ensures result < n\n  ensures result <= 10\n  decreases i / 2',
                                           'if i < 2 then a + 1 else if i < 3 then f(i / 2, n, a + 1) else f(i / 2, n, a + 1) / 2', 'i: u64, n: u64, a: u64'), POST),
    'order': (loop('decreases n\n  ensures result = 7', '7'), "decreases follows ensures"),
    'throws': (loop('ensures result = 7\n  decreases n', '7').replace(': u64\n', ': u64 throws [E]\n', 1), "decreases excludes throws and map attributes"),
    'parallel': ('@parallel ' + loop('decreases n', '7'), "decreases excludes throws and map attributes"),
    'mapped': (loop('decreases n', 'if n = 0 then 7 else f(n - 1)') + '#eval range(9).map(f).sum()\n', 'map expects a pure u64 to u64 function'),
}

# (name, rule in the source, broken rule, a false program that only the broken rule accepts)
FAULTS = [
    ('measure may stay equal', 'then"(bvult "else"(< ")+smAp(m', 'then"(bvule "else"(<= ")+smAp(m', WRONG['never ends'][0]),
    ('measure is not checked', '+smMe(e,d);', ';', WRONG['counts away'][0]),
    ('a call in a postcondition is not checked', 'if m=0||ce(153)!=eP(d)', 'if m=0||ce(152)=2||ce(153)!=eP(d)', loop('ensures f(n) = f(n)\n  decreases n', '0')),
    ('requirement of the call is not checked', 'let c:=smCP(e,e4(d))+smMe', 'let c:=smMe', loop('requires n = 0\n  decreases n', '0') + 'def g() : u64 := f(1)\n'),
    ('a promise holds before its call is checked', '+smMe(e,d);', '+smAe(e,e5(d))+smMe(e,d);', WRONG['promise before the call is checked'][0]),
    ('facts leave an if', 'let x:=smLa(c);let y:=smLa(e4(e))', 'let x:=smLa(c);let y:=smLa(c)', WRONG['leaks out of if'][0].replace(':= if x < 10 then h(x) else 0', ':= let v := if x < 10 then h(x) else 0; v')),
    ('facts enter the other arm', 'let e:=smAt(a,c)+sCk(b);put(151,d)', 'let e:=smAt(a,c)+sCk(b);0', WRONG['leaks out of if'][0]),
    ('or is read as and', 'if a=22 then 1 else 0);if (T=0', '0);if (T=0', SMALL + 'def g(x: u64) : u64 := if x < 10 || h(x) = 0 then 1 else 2\n'),
    ('a skipped call contributes its promise', 'if a=22 then"(or"else"(=>"', 'if a=22 then"(and"else"(=>"', CALL_REJECT['skipped by ||']),
    ('implies is read as or', 'if a=22 then 1 else 0);if (T=0', 'if a>=22 then 1 else 0);if (T=0', SMALL + 'def g(x: u64) : u64 := if x >= 10 -> h(x) = 0 then 1 else 2\n'),
    ('an unknown in promises is shared', 'ce(368)!=0&&e7(a)!=0', 'ce(368)!=0&&ce(369)=0&&e7(a)!=0', WRONG['unknown in a promise'][0]),
    ('unknowns are shared in measures', 'else put(368,d)+sD(b)+Cl(368)', 'else sD(b)', WRONG['unknown in a measure'][0]),
    ('unknowns are shared in requirements', 'else put(368,d)+sD(b)+Cl(368)', 'else sD(b)', WRONG['unknown in a requirement'][0]),
    ('an unknown ignores the result', 'if ce(369)=0 then 0 else a2(" v0")', 'if ce(369)=0 then 0 else a2(" (_ bv0 64)")', WRONG['unknown that depends on the result'][0]),
    ('a callback bypasses induction', 'q=0||ce(a)>2||ce(a+22)!=0||tyLp(a)', 'q=0||ce(a)>2||tyLp(a)', WRONG['worker bypass'][0]),
    ('postcondition is not checked', 'if ce(357)=0 then bD(b,c,"cannot prove postcondition")', 'if ce(357)=0 then 0 ', WRONG['wrong promise'][0]),
]


def value(expr, env):
    """Evaluate a random term. None is an operation that u64 cannot hold."""
    op = expr[0]
    if op == 'lit':
        return expr[1]
    if op == 'var':
        return env[expr[1]]
    if op == 'if':
        c = truth(expr[1], env)
        return None if c is None else value(expr[2] if c else expr[3], env)
    a, b = value(expr[1], env), value(expr[2], env)
    if a is None or b is None or op in '/%' and b == 0:
        return None
    r = {'+': lambda: a + b, '-': lambda: a - b, '*': lambda: a * b, '/': lambda: a // b, '%': lambda: a % b}[op]()
    return r if 0 <= r <= MAX else None


def truth(expr, env):
    op = expr[0]
    if op in ('&&', '||'):
        a = truth(expr[1], env)
        return a if a is None or a == (op == '||') else truth(expr[2], env)
    a, b = value(expr[1], env), value(expr[2], env)
    if a is None or b is None:
        return None
    return {'<': a < b, '<=': a <= b, '=': a == b, '!=': a != b}[op]


def show(expr):
    if expr[0] == 'lit':
        return str(expr[1])
    if expr[0] == 'var':
        return expr[1]
    if expr[0] == 'if':
        return f'(if {show(expr[1])} then {show(expr[2])} else {show(expr[3])})'
    if expr[0] == 'call':
        return f'f({", ".join(map(show, expr[1:]))})'
    return f'({show(expr[1])} {expr[0]} {show(expr[2])})'


class Loop:
    """f(i, n, a) walks i up to n or down to 0 and counts in a. Most loops have a slip somewhere."""

    def __init__(self, r):
        self.r = r
        slip = r.choice(['', '', 'requires', 'stop', 'base', 'gain', 'step', 'measure', 'ensures', 'any'])
        lit, i, n, a, res = lambda x: ('lit', x), ('var', 'i'), ('var', 'n'), ('var', 'a'), ('var', 'result')
        near = lambda x: r.choice([max(0, x - 1), x + 1, x + 1])
        pick = lambda part, good, bad: r.choice(bad if slip == part or slip == 'any' and r.random() < .3 else good)
        up, k, big = r.random() < .6, r.choice([1, 1, 2, 3]), r.choice([10, 100, 1000])
        count = a if up else ('+', a, i)  # The invariant: never above i on the way up, or n on the way down.
        self.requires = [('<=', n, lit(big)), ('<=', i, n)] + pick('requires', [[('<=', a, n), ('<=', count, i if up else n)]], [[], [('<=', a, lit(big))], [('<=', a, n)]])
        if up:
            left = ('-', n, i)
            self.stop = pick('stop', [('=', i, n)] if k == 1 else [('<', left, lit(k))], [('=', i, n), ('<', n, i), ('<', left, lit(near(k)))])
            step = pick('step', [('+', i, lit(k))], [i, ('+', i, lit(near(k))), ('*', i, lit(2))])
            measure = pick('measure', [left, left, ('*', left, lit(2)), ('/', left, lit(k))], [i, n, ('/', left, lit(k + 1)), ('-', n, a)])
        else:
            self.stop = pick('stop', [('<', i, lit(k))], [('=', i, lit(0)), ('<', i, lit(near(k))), ('<', a, lit(k))])
            step = pick('step', [('-', i, lit(k)), ('/', i, lit(2)) if k < 3 else ('-', i, lit(k))], [i, ('-', i, lit(near(k))), ('/', i, lit(1))])
            measure = pick('measure', [i, i, ('+', i, i)], [a, n, ('-', n, i), ('/', i, lit(2))])
        self.measure = measure
        self.base = pick('base', [a, a, i, ('if', ('<', a, i), a, i)], [('+', a, lit(1)), ('+', a, i), n])
        gain = pick('gain', [a, ('+', a, lit(1)), ('+', a, lit(1)), ('if', ('=', ('%', i, lit(2)), lit(0)), ('+', a, lit(1)), a)], [('+', a, lit(near(k))), ('+', a, i), n, ('*', a, lit(2))])
        call = ('call', step, n, gain)
        self.body = r.choice([call, call, ('if', ('<', a, lit(near(big // 2))), call, ('call', step, n, a)),
                              ('if', ('=', ('%', i, lit(3)), lit(0)), ('call', step, n, a), call),
                              ('%', call, ('+', n, lit(1))), ('if', ('<', i, lit(big // 3)), call, ('/', call, lit(2)))])
        self.ensures = [pick('ensures', [('<=', res, n), ('<=', res, lit(big)), ('||', ('<=', res, n), ('<', res, a)), ('<', res, ('+', n, lit(1))), ('<=', ('/', res, lit(2)), n)],
                             [('<', res, n), ('<=', a, res), ('=', res, n), ('<=', res, lit(near(big) // 2)), ('<=', res, i)]) for _ in range(r.choice([1, 1, 2]))]

    def text(self):
        clauses = [f'  requires {show(c)}' for c in self.requires] + [f'  ensures {show(c)}' for c in self.ensures]
        return ('def f(i: u64, n: u64, a: u64) : u64\n' + '\n'.join(clauses) + f'\n  decreases {show(self.measure)}\n'
                f':= if {show(self.stop)} then {show(self.base)} else {show(self.body)}\n')

    def run(self, env, fuel):
        """The result, or a reason why the proof was wrong."""
        if fuel == 0:
            raise ValueError('does not end')
        if not all(truth(c, env) for c in self.requires):
            raise ValueError(f'calls f outside its requirements at {env}')
        stop = truth(self.stop, env)
        if stop is None:
            raise ValueError(f'condition does not fit at {env}')
        result = self.go(self.base if stop else self.body, env, fuel)
        for c in self.ensures:
            if not truth(c, {**env, 'result': result}):
                raise ValueError(f'breaks {show(c)} at {env}: {result}')
        return result

    def go(self, e, env, fuel):
        if e[0] == 'call':
            args = [value(x, env) for x in e[1:]]
            if None in args:
                raise ValueError(f'argument does not fit at {env}')
            return self.run(dict(zip('ina', args)), fuel - 1)
        if e[0] == 'if':
            return self.go(e[2] if truth(e[1], env) else e[3], env, fuel)
        if e[0] in ('lit', 'var'):
            return value(e, env)
        r = value((e[0], ('lit', self.go(e[1], env, fuel)), ('lit', self.go(e[2], env, fuel))), env)
        if r is None:
            raise ValueError(f'{show(e)} does not fit at {env}')
        return r

    def states(self, count):
        found = 0
        for _ in range(count * 40):
            n = self.r.choice([0, 1, 2, 3, 5, 10, self.r.randrange(1001)])
            i = self.r.choice([0, 1, n, max(0, n - 1), self.r.randrange(n + 1), self.r.randrange(1001)])
            env = {'n': n, 'i': i, 'a': self.r.choice([0, 1, i, self.r.randrange(i + 1), self.r.randrange(1001)])}
            if all(truth(c, env) for c in self.requires):
                yield env
                found += 1
                if found == count:
                    return


HELPERS = '''def id(b: MutBytes, x: u64) : u64
  ensures result = x
:= x
def peek(b: MutBytes) : u64
  requires byteLen(b) > 0
  ensures result < 256
:= byteGet(b, 0)
def poke(b: MutBytes, x: u64) : u64
  requires byteLen(b) > 0 && x < 256
  ensures result = x
:= byteSet(b, 0, x)
def view(b: ByteBuf, x: u64) : u64
  requires x <= byteBufLen(b)
:= let s := byteBufSlice(b, 0, x); byteLen(s)
'''


def closed(r):
    """A program without inputs: helpers with random contracts, then g() that calls them."""
    known = [('id', 1), ('poke', 1)]  # Take a MutBytes and a number below 9.
    text = HELPERS
    small = lambda names: r.choice([str(r.randrange(9)), *names, *names])
    fits = lambda x: f'({x}) % 9'
    use = lambda names, slice_: '{}({}, {})'.format(r.choice(known)[0], slice_, fits(small(names)))

    def clause(opaque):
        x = r.choice(['x', 'result', 'n'])
        return r.choice([f'{x} < {r.choice([9, 9, 300])}', 'result <= x + 9', f'{x} = {x}', f'result != {r.choice([9, 77])}',
                         *([f'id(b, {x}) = {x}', f'peek(b) < {r.choice([9, 256])}', f'id(b, {x}) <= {r.choice([8, 300])}', f'peek(b) != {x}',
                            f'poke2(b, {x}) = {x}'] if opaque else [])])

    text += 'def poke2(b: MutBytes, x: u64) : u64\n  ensures result = x || byteLen(b) = 0\n:= x\n'
    for i in range(r.randrange(1, 4)):
        name, rec = f'f{i}', r.random() < .7
        inner = [f'let a := {use(["x", "n"], "b")}; ', f'let c := peek(b); let a := (c + x) % 9; ', 'let a := x; '][r.randrange(3)]
        step = f'{name}(b, ' + r.choice(['a', 'x', fits('x + 1'), fits('a + 3')]) + ', n - 1)'
        last = r.choice(['x', 'a', fits('a + x'), 'if a < x then a else x'])
        again = r.choice([step, step, f'let d := {step}; ' + fits('a + d')])
        body = f'if n = 0 then ({inner}{last}) else ({inner}{again})' if rec else inner + last
        promises = ''.join(f'  ensures {clause(True)}\n' for _ in range(r.randrange(3)))
        text += (f'def {name}(b: MutBytes, x: u64, n: u64) : u64\n  requires byteLen(b) > 0 && x < 9 && n < 9\n'
                 f'  ensures result < 9\n{promises}' + ('  decreases n\n' if rec else '') + f':= {body}\n')
        text += f'def h{i}(b: MutBytes, x: u64) : u64\n  requires byteLen(b) > 0 && x < 9\n  ensures result < 9\n:= {name}(b, x, {r.randrange(9)})\n'
        known.append((f'h{i}', 1))
    lines, names = ['let b := byteBuf(4)'], []
    for i in range(r.randrange(2, 6)):
        value = r.choice([use(names, 'byteBufMut(b, 0, 4)'), use(names, 'byteBufMut(b, 1, 3)'), f'view(byteBuf({r.randrange(4, 9)}), {r.randrange(5)})',
                          f'(if {small(names)} < {small(names)} then ' + use(names, 'byteBufMut(b, 0, 4)') + f' else {small(names)})'])
        lines.append(f'let v{i} := {value}')
        names.append(f'v{i}')
    total = names[0]
    for n in names[1:]:
        total = f'Bit.add(Bit.mul({total}, 10), {n})'
    return text, ':= ' + '; '.join(lines) + f'; {total}\n'


def guarded(r):
    """g(x, y) calls definitions with requirements, mostly under the right guard."""
    k = r.choice([1, 1, 3])
    text = LOW + (f'def dec(x: u64) : u64\n  requires x >= {k}\n:= let d := low(x); x - {k}\n'
                  f'def inc(x: u64) : u64\n  requires x <= {MAX - k}\n  ensures result > x\n:= let d := low(x); x + {k}\n'
                  'def div(x: u64, y: u64) : u64\n  requires y > 0\n:= let d := low(y); x / y\n'
                  'def small(x: u64) : u64\n  requires x < 10\n  ensures x < 10 && result <= x\n  decreases x\n:= if x = 0 then 0 else small(x - 1)\n')
    names, lines = ['x', 'y'], []
    for i in range(r.randrange(1, 5)):
        v, w, other = r.choice(names), r.choice(names), r.choice([str(r.randrange(9)), *names])
        guard, call = r.choice([(f'{v} >= {k}', f'dec({v})'), (f'{v} <= {MAX - k}', f'inc({v})'), (f'{v} > 0', f'div({w}, {v})'), (f'{v} < 10', f'small({v})'), (f'{v} = {w}', f'low({v})')])
        guard = guard if r.random() < .95 else f'{v} != {r.randrange(4)}'
        lines.append(f'let v{i} := ' + r.choice([
            f'if {guard} then {call} else {other}', f'if {guard} then (let z := {call}; low(z)) else {other}', f'if {guard} && {call} > 3 then {other} else 7',
            f'if !({guard}) || {call} > 3 then {other} else 7', f'if ({guard} -> {call} > 3) then {other} else 7', f'(let a := [if {guard} then {call} else 5, 6]; get(a, 0))']))
        names.append(f'v{i}')
    edges = [0, k - 1, k, 9, 10, MAX - k, MAX - k + 1, MAX]
    claims = [f'x != {r.choice(edges)} || y != {r.choice(edges)}' for _ in range(4)] + [f'x != {e}' for e in r.sample(edges, 2)]
    return text + 'def g(x: u64, y: u64) : u64\n', ':= ' + '; '.join(lines) + f'; {names[-1]}\n#eval 1\n', claims


def reveals(job):
    compiler, seed = job
    head, body, claims = guarded(random.Random(f'guarded{seed}'))
    code, _, error = compile_fire(compiler, head + body, '--check')
    if code:
        return ('inconclusive' if 'inconclusive' in error else 'rejected'), head + body, error
    for claim in claims:
        program = head + f'  ensures {claim}\n' + body
        if compile_fire(compiler, program, '--check')[0] == 0:
            return 'wrong', program, f'proved of every input: {claim}'
    return 'accepted', head, ''


def refute(job):
    compiler, seed = job
    r = random.Random(f'closed{seed}')
    text, body = closed(r)
    head = 'def g() : u64\n'
    code, _, error = compile_fire(compiler, text + head + body + '#eval 1\n', '--check')
    if code:
        return ('inconclusive' if 'inconclusive' in error else 'rejected'), text + head + body, error
    got = evaluate(text + head + body + '#eval g()\n')
    if len(got) != 1 or not got[0].isdigit():
        return 'wrong', text + head + body, f'does not run: {got}'
    for claim in ('false', f'result != {got[0]}', f'result = {int(got[0]) + 1}'):
        program = text + head + f'  ensures {claim}\n' + body
        if compile_fire(compiler, program + '#eval 1\n', '--check')[0] == 0:
            return 'wrong', program, f'g() is {got[0]}, but this was proved: {claim}'
    return 'accepted', text, ''


def portable(text):
    """What the Python checker says, in the form of compile_fire."""
    run = subprocess.run([sys.executable, '-B', '-c', PORTABLE, str(ROOT)], input=text, capture_output=True, text=True, timeout=120)
    return run.returncode, run.stdout, run.stderr


PORTABLE = '''import sys
sys.path.insert(0, sys.argv[1])
from check import Checker
from syntax import FireError, parse
try:
    Checker().check(parse(sys.stdin.read()))
except FireError as error:
    sys.exit(f'{error}')
'''


def judge(job):
    compiler, seed, run = job
    one = Loop(random.Random(f'loop{seed}'))
    text = one.text()
    code, _, error = compile_fire(compiler, text, '--check') if compiler else portable(text)
    if code:
        return ('inconclusive' if 'inconclusive' in error else 'rejected'), text, ''
    states = list(one.states(60))
    try:
        results = [one.run(env, 3000) for env in states]
    except ValueError as e:
        return 'wrong', text, str(e)
    if run and states:
        # The compiled loop has to agree with Python as well.
        checks = ''.join(f'#eval f({s["i"]}, {s["n"]}, {s["a"]})\n' for s in states[:12])
        got = evaluate(text + checks)
        want = [str(x) for x in results[:12]]
        if got != want:
            return 'wrong', text + checks, f'compiled code gives {got}, not {want}'
    return 'accepted', text, ''


def evaluate(text):
    with tempfile.TemporaryDirectory(prefix='fire-loop-') as tmp:
        path = Path(tmp) / 'p.fire'
        path.write_text(text)
        r = subprocess.run([str(ROOT / 'firec'), 'run', str(path)], capture_output=True, text=True, timeout=120)
        if r.returncode:
            return [r.stderr.strip()[-300:]]
        return [line.rsplit(' = ', 1)[1] for line in r.stdout.splitlines() if ' = ' in line]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--compiler', type=Path, default=ROOT / '.fire-build/firec')
    parser.add_argument('--count', type=int, default=600, help='random loops')
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    opts = parser.parse_args()
    sys.setrecursionlimit(20000)  # Python runs up to 3,000 nested calls of a loop.
    threading.stack_size(64 << 20)
    failed = []
    with tempfile.TemporaryDirectory(prefix='fire-loops-') as tmp, ThreadPoolExecutor(opts.jobs) as pool:
        for (name, (text, want)), got in zip(RIGHT.items(), pool.map(lambda p: evaluate(p[0]), RIGHT.values())):
            if 'nat' in text and 'gmp' in ' '.join(got).lower() and compile_fire(opts.compiler, text, '--check')[0] == 0:
                print(f'{name}: proved, not run (no GMP to link with)', flush=True)
            elif got[-1:] != [want]:
                failed.append(f'{name}: expected {want}, got {got}:\n{text}')
        print(f'{len(RIGHT)} right programs proved, compiled and run', flush=True)
        for (name, (text, want)), (code, _, error) in zip(WRONG.items(), pool.map(lambda p: compile_fire(opts.compiler, p[0], '--check'), WRONG.values())):
            if code == 0 or want not in error:
                failed.append(f'{name}: expected {want!r}, got {code} {error!r}:\n{text}')
        print(f'{len(WRONG)} wrong programs rejected for the right reason', flush=True)

        if shutil.which('z3'):
            # It has no slices, and only 64-bit vectors, on which Z3 gives up on the square root.
            simple = lambda programs: {n: p for n, p in programs.items() if not any(w in p[0] for w in ('Byte', 'byte', '@parallel', 'range(', 'get(', 'root('))}
            for (name, (text, _)), (code, _, error) in zip(simple(RIGHT).items(), pool.map(lambda p: portable(p[0]), simple(RIGHT).values())):
                if code and 'inconclusive' not in error:
                    failed.append(f'portable checker, {name}: {error}:\n{text}')
            for (name, (text, _)), (code, _, error) in zip(simple(WRONG).items(), pool.map(lambda p: portable(p[0]), simple(WRONG).values())):
                if code == 0 or 'Traceback' in error:
                    failed.append(f'portable checker, {name}: {code} {error}:\n{text}')
            print(f'{len(simple(RIGHT))} right and {len(simple(WRONG))} wrong programs in the portable checker', flush=True)

        broken = pool.map(build, [(opts.compiler, sources(), Path(tmp), *f[:3]) for f in FAULTS])
        for (name, *_, false), bad in zip(FAULTS, broken):
            if compile_fire(opts.compiler, false, '--check')[0] == 0:
                failed.append(f'accepts a false program ({name}):\n{false}')
            if compile_fire(bad, false, '--check')[0] != 0:
                failed.append(f'this check cannot see the fault "{name}":\n{false}')
        print(f'{len(FAULTS)} compilers with a broken rule each accept a false program', flush=True)

        for name, compiler, count in [('', opts.compiler, opts.count)] + [('portable checker, ', None, opts.count // 10)] * bool(shutil.which('z3')):
            seen = {}
            for result, text, why in pool.map(judge, [(compiler, f'{opts.seed}.{i}', compiler and i % 10 == 0) for i in range(count)]):
                seen[result] = seen.get(result, 0) + 1
                if result == 'wrong':
                    failed.append(f'{name}proved a wrong loop: {why}\n{text}')
            print(f'{name}{count} random loops: {seen}', flush=True)
            if min(seen.get('accepted', 0), seen.get('rejected', 0)) < count // 20:
                failed.append(f'{name}too few useful loops: {seen}')
        seen = {}
        for result, text, why in pool.map(refute, [(opts.compiler, f'{opts.seed}.{i}') for i in range(opts.count // 3)]):
            seen[result] = seen.get(result, 0) + 1
            if result == 'wrong':
                failed.append(f'{why}\n{text}')
        print(f'{opts.count // 3} closed programs: {seen}', flush=True)
        if seen.get('accepted', 0) < opts.count // 20:
            failed.append(f'too few useful programs: {seen}')
        seen = {}
        for result, text, why in pool.map(reveals, [(opts.compiler, f'{opts.seed}.{i}') for i in range(opts.count // 3)]):
            seen[result] = seen.get(result, 0) + 1
            if result == 'wrong':
                failed.append(f'{why}\n{text}')
        print(f'{opts.count // 3} guarded programs: {seen}', flush=True)
        if seen.get('accepted', 0) < opts.count // 20:
            failed.append(f'too few guarded programs: {seen}')
    for f in failed[:6]:
        print('FAIL:', f)
    if failed:
        raise SystemExit(f'FAIL: {len(failed)} problems')
    print('PASS: every loop that was proved ends and keeps its promise')


if __name__ == '__main__':
    main()
