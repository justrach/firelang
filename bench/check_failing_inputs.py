#!/usr/bin/env python3
"""Check firetry, which looks for an input that breaks a function whose proof failed.

  examples  one broken program for each kind of obligation, and what the report must say.
  honest    correct programs that the prover cannot settle. They are "undecided", never "broken".
  agreement programs that compute a value. firetry must compute the same as the compiled program.
  loops     random loops, most with a slip. Python runs each reported input: it must meet every
            requirement and really break the loop. Most of the wrong loops must get an input,
            and a loop that is proved must never be called broken.
  guarded   random calls behind guards, with a false claim about the inputs.
  slips     functions of the five command-line tools with one small slip each: a comparison, a
            number or a requirement. It counts how many of the refused ones get an input.
  tracked   every proved program in the repository: no declaration may be called broken.

It also checks the memory of every run. A search that copies its inputs can take all of the
machine, so firetry allocates one fixed block at the start and nothing later.

Run it after bootstrap/build.sh. For a longer search use --count 5000 --seed N.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import random
import re
import resource
import subprocess
import sys
import tempfile
import threading
import time

from check_loop_promises import ROOT, MAX, compile_fire, Loop, closed, evaluate, guarded, truth, value

TRY = ROOT / '.fire-build/firetry'
F = 'def f({}) : {}\n  {}\n:= {}\n'


def f(params, contract, body, result='u64'):
    return F.format(params, result, contract, body).replace('\n  \n', '\n')


NONE = 'ensures result = result'
# (program, parts of the report)
EXAMPLES = {
    'forward reference': ('def first(x: u64) : u64 := later(x)\ndef later(x: u64) : u64 := x + 1\n', ['broken: later, line 2', 'x = 18446744073709551615']),
    'after while': ('def f(x: u64) : u64 := { let y := x; while y < 4 { y += 1; } y + 1 }\n', ['broken: f, line 1', 'x = 18446744073709551615', 'y + 1 does not fit']),
    'addition': (f('x: u64', NONE, '(x + 4095) / 4096'), ['x = 18446744073709547521', 'x + 4095 does not fit in u64: 18446744073709547521 + 4095']),
    'subtraction': (f('a: u64, b: u64', NONE, 'a - b'), ['a = 0', 'b = 1', 'a - b would be negative: 0 - 1']),
    'multiplication': (f('a: u64', NONE, 'a * 3'), ['a = 6148914691236517206', 'does not fit in u64']),
    'division': (f('a: u64, b: u64', 'requires a > 5', 'a / b'), ['a = 6', 'b = 0', 'a / b: the divisor is 0']),
    'remainder': (f('a: u64, b: u64', NONE, 'a % (b / 2)'), ['the divisor is 0']),
    'postcondition': (f('a: u64, b: u64', 'requires a <= b\n  ensures result >= a && result < b', 'a + (b - a) / 2'), ['a = 0', 'b = 0', 'promised: result >= a && result < b', 'but the result is 0']),
    'bool result': (f('a: u64', 'ensures result', 'a != 77', 'bool'), ['a = 77', 'but the result is false']),
    'theorem': ('theorem t(x: u64, y: u64) : x < 1000 && y < 1000 && x * y = 391 -> x < y := by decide\n', ['broken: t', 'x = 23', 'y = 17']),
    'call requirement': ('def g(x: u64) : u64\n  requires x < 10\n:= x\n' + f('x: u64', NONE, 'if x < 11 then g(x) else 0'), ['x = 10', 'g(x) requires x < 10', 'called with x = 10']),
    'measure': (f('n: u64', 'decreases n', 'if n = 3 then 1 else f(n / 1)'), ['n = 0', 'goes from 0 to 0']),
    'loop step': (f('i: u64, n: u64, a: u64', 'requires i <= n && n < 1000 && a <= 1000000 && a * 2 = i * (i + 1)\n  ensures result * 2 = n * (n + 1)\n  decreases n - i',
                    'if i = n then a else f(i + 1, n, a + i)'), ['i = 0', 'n = 1', 'a = 0', 'called with i = 1, n = 1, a = 0']),
    'natural number': (f('n: nat', 'ensures result >= 1', 'n - 1', 'nat'), ['n = 0', 'but the result is 0']),
    'local array': (f('i: u64', 'requires i <= 3', 'let a := [5, 6, 7]; get(a, i)'), ['i = 3', 'the index is 3, but the length is 3']),
    'array range': (f('i: u64', NONE, 'let a := [5, 6, 7]; let b := slice(a, 1, i); len(b)'), ['is not a valid range: 1 to 0']),
    'buffer index': (f('b: Buffer, i: u64', NONE, 'let v := get(b, i); let d := drop(b); v'), ['b = []', 'i = 0', 'the index is 0, but the length is 0']),
    'buffer result': (f('b: Buffer, i: u64', 'requires i < len(b)\n  ensures len(result) = len(b) && get(result, i) = 7', 'let c := set(b, i, 7); set(c, i / 2, 0)', 'Buffer'), ['b = [0]', 'i = 0', '(this is false)']),
    'map': ('def half(x: u64) : u64\n  requires x % 2 = 0\n:= x / 2\n' + f('b: Buffer', NONE, 'let c := parMapInPlace(b, half); let n := len(c); let d := drop(c); n'), ['b = [1]', 'called with x = 1']),
    'word index': (f('w: Words, i: u64', 'requires i <= wordLen(w)', 'wordGet(w, i)'), ['w = []', 'i = 0']),
    'byte index': (f('b: Bytes', 'ensures result < 256', 'byteGet(b, byteLen(b) - 1)'), ['b = []', 'byteLen(b) - 1 would be negative']),
    'byte value': (f('b: Bytes', 'requires byteLen(b) > 2\n  ensures result != 65', 'byteGet(b, 2)'), ['65', 'but the result is 65']),
    'word in bytes': (f('b: Bytes, i: u64', 'requires i < byteLen(b)', 'byteGet64(b, i)'), ['does not fit in length 1']),
    'byte buffer index': (f('b: ByteBuf, i: u64', NONE, 'byteBufGet(b, i)'), ['the index is 0, but the length is 0']),
    'bytes range': (f('b: Bytes', 'requires byteLen(b) = 1', 'let s := byteSlice(b, 0, 2); byteLen(s)'), ['is not a valid range: 0 to 2']),
    'bytes range copied': (f('b: Bytes', 'requires byteLen(b) = 1 && byteGet(b, 0) = 65\n  ensures result != 65', 'let x := byteBufAppend(byteBuf(0), byteSlice(b, 0, 1)); byteBufGet(x, 0)'), ['b = [65]', 'but the result is 65']),
    'byte buffer range': (f('b: ByteBuf, i: u64', NONE, 'let s := byteBufSlice(b, i, 2); byteLen(s)'), ['is not a valid range']),
    'byte buffer cut': (f('b: ByteBuf, i: u64', 'ensures byteBufLen(result) = i', 'byteBufTrunc(b, i)', 'ByteBuf'), ['cannot cut to 1, the length is 0']),
    'byte buffer copy': (f('b: ByteBuf, s: Bytes, n: u64', 'ensures byteBufLen(result) >= n', 'byteBufCopy(b, 0, s, 0, n)', 'ByteBuf'), ['the ranges do not fit']),
    'shift': (f('x: u64, k: u64', 'requires k <= 64', 'Bit.shl(x, k)'), ['k = 64', 'shifts by 64']),
    'bits': (f('x: u64', 'ensures result != 5', 'Bit.xor(Bit.and(x, 15), 10)'), ['x = 15', 'but the result is 5']),
    'error': ('def g(x: u64) : u64 throws [Odd]\n:= if x % 2 = 1 then throw Odd else x\n' + f('x: u64', NONE, 'g(x)'), ['x = 1', 'fails with Odd']),
    'refined type': ('type Digit := u64 where self < 10\n' + f('x: u64', '', 'x / 10', 'Digit'), ['x = 100', 'but the result is 10']),
    'steers to rare inputs': (f('a: u64, b: u64, c: u64', 'requires a < 1000000 && b < 1000000 && c < 1000 && a * 3 = b + 8 && b = c * c && c > 100 && c % 3 = 1\n  ensures result != a', 'a'), ['but the result is']),
    'through a call with bindings': ('def at(b: Bytes, i: u64) : u64\n:= let n := byteLen(b); let j := i + 0; let k := (if j < n then byteGet(b, j) else 0); let l := (if k > 3 then k else 0); l * 2\n'
                                     + f('b: Bytes, i: u64', 'requires i < 1000', 'if at(b, i) = 14 && at(b, i + 1) = 200 then at(b, i + 2) - 9 else 1'), ['would be negative: 0 - 9']),
    'a bool that is not true': (f('a: bool, n: u64', 'requires a != true && n <= 10\n  ensures result != 6 || a', 'n * 2'), ['a = false', 'n = 3']),
    'a byte out of reach': (f('b: Bytes, y: u64', 'requires byteLen(b) = 1 && y = 300 && (byteGet(b, 0) = y || byteGet(b, 0) * 3 = 132)\n  ensures result != 44', 'byteGet(b, 0)'), ['b = [44]']),
    'parentheses in text': (f('x: u64', 'ensures result > 0 && -- (((\n    (let s := lit("(("); byteLen(s)) = 2', 'x'), ['promised: result > 0 && (let s := lit("(("); byteLen(s)) = 2']),
    'number with throws': ('def f(x: nat) : nat throws [E]\n  ensures result > 10\n:= if x = 0 then throw E else x\n', ['x = 1', 'but the result is 1']),
    'very long input': (f('b: Bytes, i: u64', 'requires byteLen(b) = 100000 && i < 100000', 'if i > 70000 && byteGet(b, i) = 7 then byteGet(b, i + 30000) else 0'), ['length 100000', 'but the length is 100000']),
    'long input': (f('b: Bytes', 'requires byteLen(b) = 100 && byteGet(b, 50) = 200\n  ensures result = 0', '1'), ['length 100', 'but the result is 1']),
}
HONEST = {
    'too weak to prove itself': (f('n: u64', 'requires n <= 100\n  ensures result <= 2 * n && result != 7\n  decreases n', 'if n = 0 then 0 else f(n - 1) + 2'), 'No failing input'),
    'a bool that must be false': (f('a: bool, n: u64', 'requires a != true && n <= 10\n  ensures result <= 2 * n && result != 7 && !a\n  decreases n', 'if n = 0 then 0 else f(a, n - 1) + 2'), 'No failing input'),
    'nine parameters': ('theorem t(' + ', '.join(f'x{i}: u64' for i in range(9)) + ') : x8 != 1 := by decide\n', 'more than 8 parameters'),
    'a hundred slices': ('theorem t(' + ', '.join(f'b{i}: Bytes' for i in range(100)) + ') : byteLen(b99) != 0 := by decide\n', 'more than 8 parameters'),
    'deep recursion': ('def rec(n: u64) : u64\n  decreases n\n:= if n = 0 then 0 else let a := rec(n - 1); a\n' + f('n: u64', 'requires n = 5000\n  ensures result = 999', 'rec(n)'), 'too long to finish'),
    'large buffer': (f('n: u64', 'requires n < 9\n  ensures result = 1', 'let b := buffer(100000 + n); let v := get(b, n); let d := drop(b); v'), 'more memory'),
    'number above 64 bits': (f('x: nat', 'ensures result = 0', 'x + 99999999999999999999999', 'nat'), 'numbers above 64 bits'),
    'uses the system': ('def f(x: u64) : u64 uses [Clock]\n  ensures result > x\n:= Clock.ns()\n', 'uses the system'),
    'type that cannot be made': (f('s: Stat, x: u64', 'ensures result < x', 'x'), 'a parameter has a type'),
}
# Closed expressions call these. Their arguments are below 1000000007, so everything fits.
# The search runs on the stack of an ordinary program. No kind of nesting may fill it.
for _name, _body in {'a sum': '{} + 1', 'a test': 'if {} > 5 then 1 else 0', 'a call': 'one({})', 'an array': 'let a := [{}, 2]; get(a, 0)', 'bits': 'Bit.xor({}, 1)',
                     'an index': 'let a := [1, 2]; get(a, {} % 2)', 'both': '({} + 1) % 100 + one({} % 7)', 'a literal': 'let s := lit("ab"); byteGet(s, {} % 2)'}.items():
    HONEST[f'deep recursion in {_name}'] = ('def one(x: u64) : u64 := x % 1000\npartial def rec(n: u64) : u64\n  requires n <= 5000\n:= '
                                             + 'if n = 0 then 0 else (' + _body.replace('{}', 'rec(n - 1)') + ') % 1000\n' + 'partial def f(n: u64) : u64\n  requires n = 5000\n:= 5 / (if rec(n) = 1999 then 1 else 0)\n', 'undecided')
OPS = ['x + y', 'x * (y % 7 + 1)', 'x / (y + 1)', 'x % (y + 1)', 'Bit.and(x, y)', 'Bit.or(x, y)', 'Bit.xor(x, y)', 'Bit.add(x, y)', 'Bit.sub(x, y)', 'Bit.mul(x, Bit.mul(x, y))',
       'Bit.shl(x, y % 64)', 'Bit.shr(x, y % 64)', 'if x < y then y - x else x - y', 'if x <= y && y != 7 || !(x > 9) then x else y', 'if (x > y -> x = 3) then x + 1 else y / 2',
       'let a := [x, y, 9]; let b := slice(a, 1, 3); get(b, x % 2) + len(b)',
       'let b := buffer(x % 5 + 1); let c := set(b, y % (x % 5 + 1), y); let n := get(c, 0); let d := drop(c); n',
       'let b := byteBuf(x % 9 + 8); let c := byteBufSet(b, y % 8, y); let d := byteBufPush(c, x); let n := byteBufGet(d, byteBufLen(d) - 1) + byteBufGet64(d, 0) % 65536; let e := byteBufDrop(d); n',
       'let b := byteBufFill(16, x); let v := patch(byteBufMutBytes(b), y); let e := byteBufDrop(b); v',
       'let b := byteBufAppend(byteBufPush64(byteBuf(0), x), lit("fire")); let c := byteBufTrunc(b, 11); let n := byteBufLen(c) * 256 + byteBufGet(c, 10); let e := byteBufDrop(c); n',
       'let b := byteBufCopy(byteBufFill(9, x), 2, lit("abcdef"), 1, 4); let q := byteBufGet64(b, 0) / 3; let c := byteBufSet64(b, 0, q); let n := byteBufGet64(c, 0); let e := byteBufDrop(c); n',
       'ctz(x) * 64 + ctz(y + 1)', 'rec(x % 50, y)']
OPS = ('def rec(n: u64, a: u64) : u64\n  requires a < 1000000007 && n < 50\n  ensures result < 1000000007\n  decreases n\n:= if n = 0 then a else rec(n - 1, (a * 3 + n) % 1000000007)\n'
       'def patch(m: MutBytes, y: u64) : u64\n  requires byteLen(m) = 16\n:= let w := byteSet32(m, 3, y); byteGet64(m, 2) % 1000003 + w % 5\n'
       + ''.join(f'def op{i}(x: u64, y: u64) : u64\n  requires x < 1000000007 && y < 1000000007\n:= {op}\n' for i, op in enumerate(OPS))), len(OPS)


PEAK = 400  # MB that one run may use
peak = [0]
answers = []  # seconds for each failed proof


def limit():
    # A second line of defence. macOS does not enforce it.
    resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))


def explain(text, at='all'):
    with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as report:
        source.write(text.encode())
        source.seek(0)
        start = time.perf_counter()
        run = subprocess.Popen([str(TRY), str(at)], stdin=source, stdout=report, stderr=report, preexec_fn=limit if sys.platform == 'linux' else None)
        _, status, usage = os.wait4(run.pid, 0)  # firetry stops itself after 30 seconds.
        run.returncode = code = os.waitstatus_to_exitcode(status)
        if at != 'all':
            answers.append(time.perf_counter() - start)
        peak[0] = max(peak[0], usage.ru_maxrss >> (10 if sys.platform == 'linux' else 20))
        report.seek(0)
        return code, report.read().decode()


def check(compiler, text):
    """(proved, message, report of firetry on the failure)"""
    code, _, error = compile_fire(compiler, text, '--check')
    at = re.match(r'firec: byte (\d+): ', error)
    if code == 0 or not at:
        return code == 0, error, ''
    return False, error, explain(text, at[1])[1]


def expression(r, depth):
    """A closed expression of checked Fire, below 1000000007."""
    if depth == 0:
        return str(r.choice([0, 1, 2, 3, 7, 10, 255, 256, 65535, 1000000006, r.randrange(100), r.randrange(1 << 28)]))
    return f'op{r.randrange(OPS[1])}({expression(r, depth - 1)}, {expression(r, depth - 1)}) % 1000000007'


def agrees(seed):
    r = random.Random(f'agree{seed}')
    if seed % 4 == 0:
        text, body = closed(r)
        text += 'def g() : u64\n' + body
    else:
        text = OPS[0] + f'def g() : u64 := {expression(r, 4)}\n'
    got = evaluate(text + '#eval g()\n')
    if len(got) != 1 or not got[0].isdigit():
        return 'not proved', text, ' '.join(got)
    # Functions that allocate buffers or mutate local state cannot occur in
    # a theorem. Put each claim on g itself to compare every generated program.
    declaration = 'def g() : u64'
    at = text.rindex(declaration) + len(declaration)
    for value, want in ((int(got[0]), 'No failing input'), (int(got[0]) + 1, 'broken: g')):
        program = text[:at] + f'\n  ensures result = {value}\n' + text[at:]
        report = explain(program, at)[1]
        if want not in report:
            return 'DIFFERS', program, f'compiled: {got[0]}\n{report}'
    return 'same', text, ''


class Measured(Loop):
    """Also checks the claim of `decreases`: a loop may end although its measure does not shrink."""
    above = None

    def run(self, env, fuel):
        measure, above = value(self.measure, env), self.above
        if all(truth(c, env) for c in self.requires) and (measure is None or above is not None and measure >= above):
            raise ValueError(f'measure does not get smaller at {env}')
        self.above = measure
        result = super().run(env, fuel)
        self.above = above
        return result


def loop(job):
    compiler, seed = job
    one = Measured(random.Random(f'find{seed}'))
    text = one.text()
    proved, error, report = check(compiler, text)
    if proved:
        report = explain(text)[1]
        return ('PROVED BUT BROKEN' if 'broken' in report else 'proved'), text, report
    states, wrong = list(one.states(60)), ''
    try:
        for env in states:
            one.above = None
            one.run(env, 3000)
    except ValueError as e:
        wrong = str(e)
    if 'broken: f' not in report:
        return ('missed' if wrong else 'undecided'), text, error + report + wrong
    env = {k: int(v) for k, v in re.findall(r'^  ([ina]) = (\d+)$', report, re.M)}
    if set(env) != set('ina') or not all(truth(c, env) for c in one.requires):
        return 'INPUT NOT ALLOWED', text, error + report
    one.above = None
    try:
        one.run(env, 3000)
    except ValueError:
        return 'found', text, report
    return 'INPUT DOES NOT BREAK IT', text, error + report


def claim(job):
    compiler, seed = job
    head, body, claims = guarded(random.Random(f'claim{seed}'))
    if compile_fire(compiler, head + body, '--check')[0]:
        return 'not proved', head + body, ''
    program = head + f'  ensures {claims[0]}\n' + body
    proved, error, report = check(compiler, program)
    return ('PROVED A FALSE CLAIM' if proved else 'found' if 'broken: g' in report else 'missed'), program, error + report


def definitions(path):
    """The definitions of a program by name, in order."""
    # Comments start with --, but not inside a string.
    text = re.sub(r'("(?:[^"\\\n]|\\.)*")|--[^\n]*', lambda m: m[1] or '', (ROOT / path).read_text())
    parts = re.split(r'(?m)^(?=(?:@parallel\s+)?(?:partial )?(?:def|type|theorem) |#eval)', text)
    named = [(re.match(r'(?:@parallel\s+)?(?:partial )?(?:def|type)\s+([\w.]+)', p), p) for p in parts]
    return {m[1]: p for m, p in named if m}


TOOLS = [definitions(f'examples/tools/pure/{name}.fire') for name in ('fawk', 'ffd', 'fgrep', 'fjq', 'fdu')]


def slip(r, text):
    changes = [(m.start(1), m.end(1), {'<': '<=', '<=': '<', '>': '>=', '>=': '>'}[m[1]]) for m in re.finditer(r'(?<![:<>!=-])(<=|>=|<|>)(?!=)', text)]
    for m in re.finditer(r'\b\d+\b', text):
        changes += [(m.start(), m.end(), str(v)) for v in (int(m[0]) - 1, int(m[0]) + 1) if 0 <= v <= MAX]
    changes += [(m.start(), m.end(), '||') for m in re.finditer('&&', text)]
    changes += [(m.start(), m.end(), '\n') for m in re.finditer(r'\n\s*requires [^\n]*', text)]
    changes += [(m.start(), m.end(), '') for m in re.finditer(r' \+ 1\b', text)]
    if not changes:
        return text
    a, b, new = r.choice(changes)
    return text[:a] + new + text[b:]


def slips(job):
    compiler, seed = job
    r = random.Random(f'slip{seed}')
    tool = r.choice(TOOLS)
    name = r.choice(list(tool))
    need, todo = set(), [name]
    while todo:
        n = todo.pop()
        if n not in need:
            need.add(n)
            todo += [w for w in set(re.findall(r'[A-Za-z_]\w*', tool[n])) if w in tool]
    text = ''.join(slip(r, tool[n]) if n == name else tool[n] for n in tool if n in need)
    proved, error, report = check(compiler, text)
    if proved or not re.search(r'cannot prove|inconclusive|unhandled error', error):
        return 'still proved' if proved else 'other error', text, ''
    if not report:
        error += f' (slip {seed})'
    if 'uses the system' in report or 'cannot be tried' in report:
        return 'cannot be tried', text, error + report
    return ('found' if 'broken: ' in report else 'missed' if 'undecided: ' in report else 'NO REPORT'), text, error + report


def tracked(job):
    compiler, path = job
    text = (ROOT / path).read_text()
    if compile_fire(compiler, text, '--check')[0]:
        return 'not proved', path, ''
    code, report = explain(text)
    return ('PROVED BUT BROKEN' if 'broken: ' in report else 'CANNOT READ' if code else 'proved'), path, report


def launcher():
    """Every way to check a program explains the failure, and says it once."""
    text = f('x: u64', NONE, '(x + 4095) / 4096')
    diagnostic = 'firec: byte 52: cannot prove addition fits u64 (line 3, column 7): := (x + 4095) / 4096\n'
    want = 'broken: f, line 1\n  x = 18446744073709547521\n  x + 4095 does not fit in u64: 18446744073709547521 + 4095\n'
    with tempfile.TemporaryDirectory(prefix='fire inputs ') as tmp:  # a name with a space
        path = Path(tmp) / 'p.fire'
        path.write_text(text)
        for args, piped in ((['check', path], None), (['check', '/dev/stdin'], text), (['axioms', '/dev/stdin'], text), (['build', path, '-o', path.with_suffix('')], None),
                            (['run', path], None), (['test', path], None), (['check', '--incremental', path], None)):
            r = subprocess.run([str(ROOT / 'firec'), *map(str, args)], input=piped, stdin=None if piped else subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
            if (r.returncode != 1 or r.stderr.count(diagnostic) != 1 or r.stderr.count('broken: ') != 1 or want not in r.stderr):
                return f'{args[0]} {args[1]}: {r}'
        r = subprocess.run([str(ROOT / 'firec'), 'check', '--json', str(path)], capture_output=True, text=True, timeout=120)
        # A copy of the launcher with a compiler that leaves a busy worker behind.
        copy = Path(tmp) / 'copy'
        (copy / '.fire-build').mkdir(parents=True)
        (copy / 'firec').write_bytes((ROOT / 'firec').read_bytes())
        for name in ('bootstrap', 'runtime', 'std'):
            (copy / name).symlink_to(ROOT / name)
        compiler = copy / '.fire-build/firec'
        compiler.write_text('#!/bin/sh\nsleep 25 < /dev/null > /dev/null 2>&1 &\necho "firec: a failure" >&2\nexit 1\n')
        compiler.chmod(0o700)
        for action in ('check', 'build', 'axioms'):
            start = time.monotonic()
            late = subprocess.run(['/bin/sh', str(copy / 'firec'), action, str(path)], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
            if late.returncode != 1 or late.stderr != 'firec: a failure\n' or time.monotonic() - start > 15:
                return f'{action} waits for a worker: {late}'
    return None if r.returncode == 1 and '"ok":false' in r.stdout and 'broken: f, line 1' in r.stdout else f'json: {r}'


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--compiler', type=Path, default=ROOT / '.fire-build/firec')
    parser.add_argument('--count', type=int, default=300, help='random loops')
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--show', type=int, default=0, help='print this many of the wrong programs without an input')
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    opts = parser.parse_args()
    sys.setrecursionlimit(20000)
    threading.stack_size(64 << 20)
    failed = []
    with ThreadPoolExecutor(opts.jobs) as pool:
        for (name, (text, want)), (proved, error, report) in zip(EXAMPLES.items(), pool.map(lambda p: check(opts.compiler, p[0]), EXAMPLES.values())):
            if proved or 'broken: ' not in report or any(w not in report for w in want):
                failed.append(f'{name}: expected {want}, got {proved} {error}{report}\n{text}')
        for (name, (text, want)), (proved, error, report) in zip(HONEST.items(), pool.map(lambda p: check(opts.compiler, p[0]), HONEST.values())):
            if proved or 'undecided: ' not in report or want not in report:
                failed.append(f'{name}: expected {want!r}, got {proved} {error}{report}\n{text}')
        print(f'{len(EXAMPLES)} broken and {len(HONEST)} undecided programs explained', flush=True)

        problem = launcher()
        if problem:
            failed.append(problem)
        print('every command explains the failure', flush=True)

        def group(name, work, jobs, bad, good, least):
            seen = Counter()
            for result, text, why in pool.map(work, jobs):
                seen[result] += 1
                if opts.show and result == bad and seen[bad] <= opts.show:
                    print(f'-- {name}, {bad}:\n{text[-1500:]}\n{why}', flush=True)
                if result.isupper():
                    failed.append(f'{name}: {result}\n{text}\n{why}')
            print(f'{name}: {dict(seen)}', flush=True)
            tried = seen[good] + seen[bad]
            # A share of a few programs says nothing.
            if tried >= 20 and seen[good] < least * tried or seen[good] < min(5, len(jobs) // 25):
                failed.append(f'{name}: too few {good}: {dict(seen)}')

        seeds = [(opts.compiler, f'{opts.seed}.{i}') for i in range(opts.count)]
        group('agreement with compiled programs', agrees, range(opts.seed * 1000000, opts.seed * 1000000 + opts.count // 3), 'not proved', 'same', .5)
        group('loops', loop, seeds, 'missed', 'found', .9)
        group('false claims', claim, seeds[:opts.count // 3], 'missed', 'found', .5)
        group('slips in the tools', slips, [(opts.compiler, f'{opts.seed}.{i}') for i in range(opts.count * 2)], 'missed', 'found', .5)
        files = subprocess.check_output(['git', 'ls-files', '*.fire'], cwd=ROOT, text=True).split()
        group('tracked programs', tracked, [(opts.compiler, p) for p in files if not p.startswith('bootstrap/')], 'not proved', 'proved', .5)
    answers.sort()
    print(f'{len(answers)} answers: median {answers[len(answers) // 2] * 1000:.0f} ms, 9 of 10 within {answers[len(answers) * 9 // 10] * 1000:.0f} ms, slowest {answers[-1] * 1000:.0f} ms')
    print(f'the largest run of firetry used {peak[0]} MB', flush=True)
    if peak[0] > PEAK:
        failed.append(f'firetry used {peak[0]} MB, more than {PEAK}')
    for problem in failed[:8]:
        print('FAIL:', problem if len(problem) < 3000 else f'{problem[:200]}\n...\n{problem[-2500:]}')
    if failed:
        raise SystemExit(f'FAIL: {len(failed)} problems')
    print('PASS: every reported input breaks its function')


if __name__ == '__main__':
    main()
