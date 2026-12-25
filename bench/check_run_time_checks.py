#!/usr/bin/env python3
"""Check `checks`: a promise that is not proved, but tested when the function returns.

  programs  right ones compile and print the right value, or stop with the right message; the
            note names every promise that is not proved.
  abuse     attempts to prove something with a promise that nothing ever tests. All must fail.
  faults    compilers with one broken rule each. A false program below must expose it.
  random    functions with a random body and a random promise, and callers with random claims.
            Whatever the compiler proves of a caller, Python then runs: for each input it must
            stop at a false promise or keep the claim. Some of them are compiled and run as well.

Run it after bootstrap/build.sh. For a longer search use --count 5000 --seed N.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import random
import re
import subprocess
import tempfile

from check_loop_promises import ROOT, build, compile_fire, sources

NOTE = 'firec: not proved, checked while it runs (byte '
BAD = 'def bad(x: u64) : u64\n  checks {}\n:= x\n'
CONTRACT = 'a function that checks a promise while it runs cannot be used in a contract or theorem'
POST = 'cannot prove postcondition'

F3 = 'def f(x: u64) : u64\n  checks result != 3\n:= x\n'

# (program, exit code, what it prints)
RIGHT = {
    'kept': ('def f(a: u64) : u64\n  checks result * 2 = a\n:= a / 2\n#eval f(6)\n', 0, ['f(6) = 3']),
    'broken': ('def f(a: u64) : u64\n  checks result * 2 = a\n:= a / 2\n#eval f(6)\n#eval f(7)\n', 1, ['f(6) = 3', 'Fire: check failed in f: result * 2 = a']),
    'second promise': ('def f(a: u64) : u64\n  checks result <= a\n  checks result != 4\n:= a / 2\n#eval f(8)\n', 1, ['Fire: check failed in f: result != 4']),
    'after a proved promise': ('def f(a: u64) : u64\n  ensures result <= a\n  checks result != 4\n:= a / 2\n#eval f(9)\n', 1, ['Fire: check failed in f: result != 4']),
    'proves a promise': ('def f(a: u64) : u64\n  ensures result != 4\n  checks result > 5\n:= a / 2\n#eval f(12)\n', 0, ['f(12) = 6']),
    'caller relies on it': ('def f(a: u64) : u64\n  checks result >= 3 && result <= a\n:= a / 2\ndef g(a: u64) : u64\n  requires a <= 100\n  ensures result <= 97\n:= f(a) - 3\n#eval g(11)\n', 0, ['g(11) = 2']),
    'caller stops': ('def f(a: u64) : u64\n  checks result >= 3\n:= a / 2\ndef g(a: u64) : u64 := f(a) - 3\n#eval g(1)\n', 1, ['Fire: check failed in f: result >= 3']),
    'partial': ('partial def d(n: u64, a: u64) : u64 := if n = 0 || a > 100 then a else d(n / 10, a + 1)\npartial def size(n: u64) : u64\n  checks result <= 2\n:= d(n, 0)\n'
                'partial def f(n: u64) : u64 := let a := [4, 5, 6]; get(a, size(n))\n#eval f(12)\n#eval f(123)\n', 1, ['f(12) = 6', 'Fire: check failed in size: result <= 2']),
    'inside a loop': ('def f(a: u64) : u64\n  checks result != 3\n:= a\ndef sum(n: u64, a: u64) : u64\n  requires n <= 100 && a <= 10000 - n * 100\n  ensures result <= 10000\n  decreases n\n'
                      ':= if n = 0 then a else sum(n - 1, a + f(n) % 100)\n#eval sum(2, 0)\n#eval sum(5, 0)\n', 1, ['sum(2, 0) = 3', 'Fire: check failed in f: result != 3']),
    'buffer': ('def clear(b: Buffer, i: u64) : Buffer\n  requires i < len(b)\n  ensures len(result) = len(b)\n  checks get(result, 0) = 0\n:= set(b, i, 0)\n'
               'def g(i: u64) : u64\n  requires i < 3\n:= let b := clear(set(buffer(3), 0, 7), i); let n := get(b, 0) + len(b); let d := drop(b); n\n#eval g(0)\n#eval g(1)\n', 1,
               ['g(0) = 3', 'Fire: check failed in clear: get(result, 0) = 0']),
    'byte buffer': ('def pad(b: ByteBuf) : ByteBuf\n  requires byteBufLen(b) < 100\n  checks byteBufGet(result, 0) = 65\n  checks byteBufLen(result) > 0\n:= byteBufPush(b, 65)\n#eval 1\n', None, []),
    'bool': ('def f(a: u64) : bool\n  checks result || a < 5\n:= a > 7\n#eval f(9)\n#eval f(6)\n', 1, ['f(9) = true', 'Fire: check failed in f: result || a < 5']),
    'natural numbers': ('def f(a: nat) : nat\n  checks result > a\n:= a * a\n#eval f(20000000000000000000)\n#eval f(1)\n', 1, ['= 400000000000000000000000000000000000000', 'Fire: check failed in f: result > a']),
    'compares with a slower way': ('def slow(n: u64) : u64\n  requires n <= 1000\n  ensures result <= n * 1000\n  decreases n\n:= if n = 0 then 0 else slow(n - 1) + n % 1000\n'
                                   'def fast(n: u64) : u64\n  requires n <= 1000\n  checks result = slow(n)\n:= n * (n + 1) / 2\n#eval fast(9)\n#eval fast(1000)\n', 1, ['fast(9) = 45', 'Fire: check failed in fast: result = slow(n)']),
    'result not used': (F3 + 'def g(x: u64) : u64 := let a := f(x); 1\n#eval g(4)\n#eval g(3)\n', 1, ['g(4) = 1', 'Fire: check failed in f: result != 3']),
    'times zero': (F3 + 'def g(x: u64) : u64 := f(x) * 0\n#eval g(4)\n#eval g(3)\n', 1, ['g(4) = 0', 'Fire: check failed in f: result != 3']),
    'both branches equal': (F3 + 'def g(x: u64) : u64 := if f(x) = 9 then 1 else 1\n#eval g(3)\n', 1, ['Fire: check failed in f: result != 3']),
    'not used in a loop': (F3 + 'def g(n: u64, a: u64) : u64\n  decreases n\n:= if n = 0 then a else let k := f(n); g(n - 1, a)\n#eval g(2, 7)\n#eval g(5, 7)\n', 1, ['g(2, 7) = 7', 'Fire: check failed in f: result != 3']),
    'after try and catch': ('def g(x: u64) : u64 throws [E]\n:= if x = 0 then throw E else x\ndef f(x: u64) : u64\n  checks result > 10\n:= try g(x) catch E then 20\n#eval f(0)\n#eval f(1)\n', 1, ['f(0) = 20', 'Fire: check failed in f: result > 10']),
    'the catch breaks it': ('def g(x: u64) : u64 throws [E]\n:= if x = 0 then throw E else x\ndef f(x: u64) : u64\n  checks result > 10\n:= try g(x) catch E then 0\n#eval f(12)\n#eval f(0)\n', 1, ['f(12) = 12', 'Fire: check failed in f: result > 10']),
    'partial code that calls itself': ('def f(x: u64) : u64\n  checks result > 10\n:= x\npartial def p(n: u64) : u64\n:= if n = 0 then f(11) else let r := p(n - 1); if r < 10 then r + 1 else 0\n#eval p(3)\n', 0, ['p(3) = 2']),
    'literals': ('def f(x: u64) : u64\n  checks (let s := lit("ab"); let t := lit("b"); byteGet(s, 0) = x || byteGet(t, 0) = x)\n:= x\n#eval f(98)\n#eval f(99)\n', 1, ['f(98) = 98', 'Fire: check failed in f: (let s']),
    'partial with both': ('partial def f(x: u64) : u64\n  ensures result <= x\n  checks result > 1\n:= x\n#eval f(5)\n#eval f(0)\n', 1, ['f(5) = 5', 'Fire: check failed in f: result > 1']),
    'return': ('def f(x: u64) : u64\n  checks result > 1\n{ return x }\n#eval f(1)\n', 1, ['Fire: check failed in f: result > 1']),
    'return from a loop': ('def f(x: u64) : u64\n  checks result = 3\n:= { while x > 0 { if x = 4 { return 7; } x -= 1; } 3 }\n#eval f(2)\n#eval f(5)\n',
                           1, ['f(2) = 3', 'Fire: check failed in f: result = 3']),
    'the word is not reserved': ('def checks(checks: u64) : u64\n  checks result = checks\n:= checks\n#eval checks(4)\n', 0, ['checks(4) = 4']),
}
WRONG = {
    'theorem about it': (BAD.format('false') + 'theorem t(x: u64) : bad(x) = 0 -> 1 = 2 := by decide\n', CONTRACT),
    'in ensures': (BAD.format('false') + 'def g(x: u64) : u64\n  ensures bad(x) = x || result = 9\n:= x\n', CONTRACT),
    'in requires': (BAD.format('false') + 'def g(x: u64) : u64\n  requires bad(x) = x\n:= x\n', CONTRACT),
    'in decreases': (BAD.format('x > 5') + 'def g(x: u64) : u64\n  decreases bad(x)\n:= if x = 0 then 0 else g(x - 1)\n', CONTRACT),
    'in checks': (BAD.format('false') + 'def g(x: u64) : u64\n  checks bad(x) = x\n:= x\n', CONTRACT),
    'through a caller': (BAD.format('false') + 'def g(x: u64) : u64 := bad(x)\ntheorem t(x: u64) : g(x) = 1 := by decide\n', CONTRACT),
    'through a loop': (BAD.format('false') + 'def g(n: u64) : u64\n  ensures result = 7\n  decreases n\n:= if n = 0 then 7 else let a := bad(n); g(n - 1)\ntheorem t(x: u64) : g(x) = 1 := by decide\n', CONTRACT),
    'in all': ('def bad(x: u64) : bool\n  checks false\n:= true\ndef g(b: View) : u64\n  requires all(b, bad)\n:= 0\n', 'all requires a pure'),
    'in a map': (BAD.format('x > 5') + 'def g(b: Buffer) : Buffer := parMapInPlace(b, bad)\n', 'parMap requires a pure'),
    'not on the other branch': (BAD.format('result > 5') + 'def g(x: u64) : u64\n  ensures x > 5\n:= if x > 9 then bad(x) else 0\n', POST),
    'not before the call': (BAD.format('result > 5') + 'def g(x: u64) : u64 := let a := x - 6; bad(x) + a % 2\n', 'cannot prove subtraction'),
    'not of another argument': (BAD.format('x > 5') + 'def g(x: u64, y: u64) : u64\n  ensures y > 5\n:= bad(x)\n', POST),
    'its own arithmetic': ('def f(x: u64) : u64\n  checks result * 3 > 1\n:= x\n', 'cannot prove multiplication fits u64'),
    'its own requirements': ('def h(x: u64) : bool\n  requires x < 9\n:= x > 1\ndef f(x: u64) : u64\n  checks h(result)\n:= x\n', 'cannot prove call requirement'),
    'calls itself': ('def f(x: u64) : u64\n  checks result > 1\n  decreases x\n:= if x = 0 then 0 else f(x - 1)\n', "'checks' cannot be combined with decreases, throws or a map attribute"),
    'partial calls itself': ('partial def f(x: u64) : u64\n  checks result > 1\n:= if x = 0 then 0 else f(x - 1)\n', "'checks' needs a function that does not call itself"),
    'throws': ('def f(x: u64) : u64 throws [E]\n  checks result > 1\n:= if x = 0 then throw E else x\n', "'checks' cannot be combined"),
    'parallel': ('@parallel def f(x: u64) : u64\n  checks result > 1\n:= x\n', "'checks' cannot be combined"),
    'parallel wrapper': (BAD.format('false') + '@parallel def g(x: u64) : u64 := bad(x)\n', '@parallel requires a pure definition'),
    'partial with ensures': ('partial def f(x: u64) : u64\n  ensures result > 1\n  checks result > 0\n:= x\n', POST),
    'moved buffer': ('def f(b: Buffer) : Buffer\n  checks len(result) = len(b)\n:= b\n', 'use of moved Buffer'),
    'another literal': ('def f(x: u64) : u64\n  ensures (let s := lit("b"); byteGet(s, 0) = x)\n  checks (let s := lit("a"); byteGet(s, 0) = x)\n:= x\n', POST),
    'before ensures': ('def f(x: u64) : u64\n  checks result > 1\n  ensures result > 0\n:= x\n', "expected ':=' after signature"),
}
# (name, rule in the source, broken rule, a false program that only the broken rule accepts)
FAULTS = [
    ('calls are not marked', 'put(d+23,q)+put(d+15,eF(d)+32768)', 'put(d+23,q)', WRONG['in all'][0]),
    ('callers are not marked', 'let z:=tyMark(d);put(e+7,d)', 'put(e+7,d)', WRONG['through a caller'][0].replace(':= bad(x)', ':= let a := bad(x); 1')),
    ('theorems may use it', 'eF(d)>=32768&&ce(107)!=0', 'false', WRONG['theorem about it'][0]),
    ('stopping is a fact everywhere', 'e8(v)=162 then smAt(e2(b),0)', 'e8(v)=162 then a2("(assert false) ")', 'def f(x: u64) : u64\n  ensures result > 5\n  checks result > 1\n:= x\n'),
    ('all literals of one length are the same', '&&sys_memcmp(ce(e+11),ce(f+11),n)=0 then', ' then', WRONG['another literal'][0]),
    ('the wrong thing is tested', 'aI(8,t,f,erW(t,0),err(', 'aI(8,t,stL(3,t),erW(t,0),err(',
     'def f(x: u64) : u64\n  ensures result > 5\n  checks result > 1\n:= x\n'),
    ('loops are not marked', 'if eF(d)<32768||eF(a)>=32768', 'if ce(a)=2||eF(d)<32768||eF(a)>=32768', WRONG['through a loop'][0].replace('g(x) = 1 :=', 'g(x) = 7 -> x = 0 :=').replace('ensures result = 7', 'ensures n = 0')),
]


def note(text):
    """The names and promises that the compiler must mention."""
    return re.findall(r'def (\w+)[^\n]*\n(?:  (?:requires|ensures)[^\n]*\n)*((?:  checks [^\n]*\n)+)', text)


def launcher():
    """What the commands say. A promise that is not proved is never silent, except when a program runs."""
    text = 'def f(x: u64) : u64\n  checks result > 10\n    && result < 20\n:= x\n#eval f(12)\n'
    with tempfile.TemporaryDirectory(prefix='fire checks ') as tmp:  # a name with a space
        path = Path(tmp) / 'p.fire'
        path.write_text(text)

        def fire(*args):
            r = subprocess.run([str(ROOT / 'firec'), *map(str, args)], input=text, capture_output=True, text=True, timeout=120)
            return r.returncode, r.stdout, re.sub(r'(?m)^(ld: warning|proof cache: ).*\n', '', r.stderr)
        note = 'firec: not proved, checked while it runs (byte 45): f: result > 10\n    && result < 20\n'
        found = 'broken: f, line 1\n  x = 0\n  promised: result > 10 && result < 20\n  but the result is 0\n'
        for args, code, out, err in ((['check', path], 0, f'checked {path}\n', note + found), (['test', path], 0, 'f(12) = 12', note + found),
                                     (['check', '/dev/stdin'], 0, 'checked /dev/stdin\n', note + found), (['check', '--incremental', path], 0, f'checked {path}\n', note + found),
                                     (['build', path, '-o', path.with_suffix('')], 0, 'built ', note), (['run', path], 0, 'f(12) = 12\n', '')):
            got = fire(*args)
            if got[0] != code or out not in got[1] or got[2] != err:
                return f'{args[0]}: {got}'
        got = fire('axioms', '/dev/stdin')
        if (got[0] or got[2] != note or 'proof: verified, except promises that are checked while it runs' not in got[1]
                or 'fire_os_stop [standard: runtime/os.c]' not in got[1]):
            return f'axioms: {got}'
        got = fire('axioms', path)
        if got[0] or got[2] != note:
            return f'axioms from file: {got}'
        got = fire('check', path, '--json')
        if got[0] or '"ok":true' not in got[1] or 'broken: f' not in got[1]:
            return f'json: {got}'
        path.write_text(text.replace('  checks', '  ensures result > 15\n  checks'))
        got = fire('axioms', path)
        if not got[0] or 'proof: verified' in got[1] or POST not in got[2]:
            return f'axioms with a false claim: {got}'
        path.write_text(text.split('#eval')[0] + 'def main(x: u64) : u64 := f(x)\n')
        got = fire('axioms', '--lib', 'entry', path)
        if not got[0] or got[2].count(note) != 1 or 'library entry may use at most' not in got[2]:
            return f'library entry that depends on a runtime test: {got}'
        path.write_text('def main(x: u64) : u64\n  ensures result > 0\n:= x\n')
        got = fire('axioms', '--lib', 'entry', path)
        if not got[0] or 'proof: verified' in got[1] or POST not in got[2]:
            return f'library axioms with a false claim: {got}'
    pack = subprocess.run([str(ROOT / '.fire-build/firec'), '--package', 'p'], input='def p.f(x: u64) : u64\n  checks result > 0\n:= x\ntheorem p.t(x: u64) : x = x := by decide\n',
                          capture_output=True, text=True)
    return None if pack.returncode and 'packages allow only pure total definitions' in pack.stderr else f'package: {pack}'


def run(text):
    with tempfile.TemporaryDirectory(prefix='fire-checks-') as tmp:
        path = Path(tmp) / 'p.fire'
        path.write_text(text)
        built = subprocess.run([str(ROOT / 'firec'), 'build', str(path), '-o', str(path.with_suffix(''))], capture_output=True, text=True, timeout=120)
        if built.returncode:
            return None, built.stderr[-300:]
        r = subprocess.run([str(path.with_suffix(''))], capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr


def right(compiler, program):
    text, code, lines = program
    checked, _, notes = compile_fire(compiler, text, '--check')
    if checked:
        return f'not accepted: {notes}'
    for name, promises in note(text):
        for promise in promises.strip().split('\n'):
            if f'): {name}: {promise.strip()[7:]}' not in notes:
                return f'no note about {promise.strip()!r}: {notes}'
    if notes.count(NOTE) != text.count('\n  checks '):
        return f'notes: {notes}'
    if code is None:
        return None
    got, output = run(text)
    if got is None and 'gmp' in output:
        return None
    if got != code or any(line not in output for line in lines):
        return f'expected {code} {lines}, got {got} {output!r}'
    return None


# Random programs. An expression is a pair of Fire text and a Python function of the environment.
def term(r, names, depth):
    if depth == 0 or r.random() < .2:
        if r.random() < .3:
            k = r.randrange(12)
            return str(k), lambda e: k
        n = r.choice(names)
        return n, lambda e: e[n]
    (a, fa), (b, fb) = term(r, names, depth - 1), term(r, names, depth - 1)
    k = r.randrange(1, 9)
    return r.choice([
        (f'({a} + {b})', lambda e: fa(e) + fb(e)),
        (f'({a} / {k})', lambda e: fa(e) // k),
        (f'({a} % {k})', lambda e: fa(e) % k),
        (f'(if {a} < {b} then {b} - {a} else {a})', lambda e: fb(e) - fa(e) if fa(e) < fb(e) else fa(e)),
        (f'(if {a} = {k} then {b} else {a})', lambda e: fb(e) if fa(e) == k else fa(e))])


def claim(r, names):
    x, y, k = r.choice(names), r.choice(names), r.randrange(10)
    return r.choice([
        (f'{x} < {k + 1}', lambda e: e[x] < k + 1), (f'{x} >= {k}', lambda e: e[x] >= k), (f'{x} != {k}', lambda e: e[x] != k),
        (f'{x} <= {y} + {k}', lambda e: e[x] <= e[y] + k), (f'{x} % 2 = {k % 2}', lambda e: e[x] % 2 == k % 2),
        (f'({x} > {k} || {y} < {k})', lambda e: e[x] > k or e[y] < k)])


class Stop(Exception):
    pass


def program(r):
    """f has a promise that is only checked. g calls it and makes claims."""
    body, f = term(r, ['x'], 2)
    promise, p = claim(r, ['result', 'result', 'x'])

    def call(x):
        v = f({'x': x})
        if not p({'x': x, 'result': v}):
            raise Stop
        return v
    text = f'def f(x: u64) : u64\n  requires x <= 1000\n  checks {promise}\n:= {body}\n'
    arg, fa = term(r, ['x', 'y'], 1)
    k = r.randrange(9)
    shape, g = r.choice([
        ('let a := f({0} % 1001); a', lambda e: call(fa(e) % 1001)),
        (f'let a := f({{0}} % 1001); if a > {k} then a - {k} else a', lambda e: (lambda a: a - k if a > k else a)(call(fa(e) % 1001))),
        (f'if x > {k} then f(x) else {{0}}', lambda e: call(e['x']) if e['x'] > k else fa(e)),
        (f'if x < {k} && f(y) > 3 then {{0}} else y', lambda e: fa(e) if e['x'] < k and call(e['y']) > 3 else e['y']),
        ('let a := f(x); let b := f(y); a + b', lambda e: (lambda a: a + call(e['y']))(call(e['x'])))])
    return text, 'def g(x: u64, y: u64) : u64\n  requires x <= 1000 && y <= 1000\n', f':= {shape.format(arg)}\n', g


def judge(job):
    compiler, seed, compiled = job
    r = random.Random(f'checks{seed}')
    text, head, body, g = program(r)
    if compile_fire(compiler, text + head + body, '--check')[0]:
        return 'rejected', '', ''
    values = [0, 1, 2, 3, 5, 8, 9, 10, 77, 999, 1000]
    inputs = [(x, y) for x in values for y in values] + [(r.randrange(1001), r.randrange(1001)) for _ in range(400)]
    results = {}
    for x, y in inputs:
        try:
            results[x, y] = g({'x': x, 'y': y})
        except Stop:
            results[x, y] = None
    proved = 0
    for _ in range(12):
        want, c = claim(r, ['result', 'x', 'y'])
        source = text + head + f'  ensures {want}\n' + body
        if compile_fire(compiler, source, '--check')[0] == 0:
            proved += 1
            for (x, y), v in results.items():
                if v is not None and not c({'x': x, 'y': y, 'result': v}):
                    return 'WRONG', source, f'proved, but g({x}, {y}) = {v}'
    if compiled:
        for x, y in r.sample(inputs, 3):
            code, output = run(text + head + body + f'#eval g({x}, {y})\n')
            v = results[x, y]
            if (code, v is None) not in ((0, False), (1, True)) or (f') = {v}\n' if v is not None else 'Fire: check failed in f: ') not in output:
                return 'WRONG', text + head + body, f'g({x}, {y}): expected {v}, got {code} {output!r}'
    stops = sum(v is None for v in results.values())
    return ('always stops' if stops == len(results) else 'may stop' if stops else 'never stops') + (', claims proved' if proved else ''), source, ''


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--compiler', type=Path, default=ROOT / '.fire-build/firec')
    parser.add_argument('--count', type=int, default=300, help='random programs')
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    opts = parser.parse_args()
    failed = []
    with tempfile.TemporaryDirectory(prefix='fire-checks-') as tmp, ThreadPoolExecutor(opts.jobs) as pool:
        for (name, p), problem in zip(RIGHT.items(), pool.map(lambda p: right(opts.compiler, p), RIGHT.values())):
            if problem:
                failed.append(f'{name}: {problem}\n{p[0]}')
        print(f'{len(RIGHT)} programs keep, or stop at, their promises', flush=True)
        for (name, (text, want)), (code, _, error) in zip(WRONG.items(), pool.map(lambda p: compile_fire(opts.compiler, p[0], '--check'), WRONG.values())):
            if code == 0 or want not in error:
                failed.append(f'{name}: expected {want!r}, got {code} {error!r}\n{text}')
        print(f'{len(WRONG)} wrong programs rejected for the right reason', flush=True)
        problem = launcher()
        if problem:
            failed.append(problem)
        print('the commands say which promises are not proved', flush=True)
        broken = pool.map(build, [(opts.compiler, sources(), Path(tmp), *f[:3]) for f in FAULTS])
        for (name, _, _, false), bad in zip(FAULTS, broken):
            if compile_fire(opts.compiler, false, '--check')[0] == 0:
                failed.append(f'accepts a false program ({name}):\n{false}')
            if compile_fire(bad, false, '--check')[0]:
                failed.append(f'this check cannot see the fault "{name}":\n{false}\n{compile_fire(bad, false, "--check")[2]}')
        print(f'{len(FAULTS)} compilers with a broken rule each are noticed', flush=True)
        seen = Counter()
        for result, text, why in pool.map(judge, [(opts.compiler, f'{opts.seed}.{i}', i % 10 == 0) for i in range(opts.count)]):
            seen[result] += 1
            if result == 'WRONG':
                failed.append(f'{why}\n{text}')
        print(f'{opts.count} random programs: {dict(seen)}', flush=True)
        if seen['may stop, claims proved'] < opts.count // 20:
            failed.append(f'too few useful programs: {dict(seen)}')
    for f in failed[:8]:
        print('FAIL:', f)
    if failed:
        raise SystemExit(f'FAIL: {len(failed)} problems')
    print('PASS: a promise that is not proved is tested, and nothing false follows from it')


if __name__ == '__main__':
    main()
