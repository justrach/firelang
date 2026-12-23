#!/usr/bin/env python3
"""Differential regressions for guards a register loop checks once, before it starts.

bootstrap/xloop.fire may drop a guard from the fast x86-64 loop when one probe at
the largest counter decides it for every iteration (model: proofs/X64Probe.lean).
Guards on values the loop changes, on shrinking or wrapping expressions, and
guards written before the loop header must still run in source order.

  1. Named programs with fixed results. Each is a miscompile the pass, or the
     parameter staging next to it, once produced.
  2. Seeded random self-tail loops compared with a Python interpreter.

Both run natively, and also for the other architecture where this host can run
it (Rosetta 2, or qemu-user on Linux), so x86-64 and ARM64 answer the same cases.
Known ARM64 miscompiles are listed in ARM64_KNOWN_WRONG and printed, not hidden.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import platform
import random
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MASK = (1 << 64) - 1
STEP_CAP = 1500

# Random loops the ARM64 backend (bootstrap/loop.fire) gets wrong today. They
# predate this check and are not caused by the x86-64 probe. Every run prints
# them; any other mismatch fails. Remove a seed once the backend is fixed.
ARM64_KNOWN_WRONG = (70, 186, 192)

# (what goes wrong, program, [(call, result)])
NAMED = [
    ('accumulator guard probed once', '''
partial def addUp(s: Bytes, i: u64, stop: u64, acc: u64) : u64 :=
  if i >= stop || i >= byteLen(s) then acc else
  if acc > 5 then 100 + i % 50 else
  addUp(s, i + 1, stop, acc % 1000 + byteGet(s, i))
''', [('addUp(lit("\\t\\t\\t\\t"), 0, 4, 0)', 101)]),
    ('left side shrinks as the counter grows', '''
partial def shrink(s: Bytes, i: u64, stop: u64, acc: u64) : u64 :=
  if i >= stop || i >= byteLen(s) || i > 50 then acc else
  if 60 - i > 57 then 200 + i else
  shrink(s, i + 1, stop, (acc % 7 + byteGet(s, i)) % 7)
''', [('shrink(lit("abcdefgh"), 0, 8, 0)', 200)]),
    ('loop limit moves', '''
partial def grow(s: Bytes, i: u64, stop: u64, acc: u64) : u64 :=
  if i >= stop || i >= byteLen(s) then i else
  grow(s, i + 1, if stop < 100 then stop + 2 else stop, (acc % 7 + byteGet(s, i)) % 7)
''', [('grow(lit("abcdefgh"), 0, 2, 0)', 8)]),
    ('left side is periodic', '''
partial def period(s: Bytes, i: u64, stop: u64, acc: u64) : u64 :=
  if i >= stop || i >= byteLen(s) then acc else
  if i % 4 > 2 then 200 + i else
  period(s, i + 1, stop, (acc % 7 + byteGet(s, i)) % 7)
''', [('period(lit("abcdefghi"), 0, 9, 0)', 203)]),
    ('second counter with its own step', '''
partial def second(s: Bytes, i: u64, stop: u64, j: u64) : u64 :=
  if i >= stop || i >= byteLen(s) then 50 else
  if j > 10 then 200 + i else
  second(s, i + 1, stop, j % 1000 + 1 + byteGet(s, i) % 4)
''', [('second(lit("dddddddddddddddddddd"), 0, 20, 0)', 211)]),
    ('left side wraps at the probe', '''
partial def wrap(s: Bytes, i: u64, stop: u64, m: u64, acc: u64) : u64
  requires m <= 100
:=
  if i >= stop then 1 else
  if i >= m then 2 else
  if i + 8 > byteLen(s) then 3 else
  wrap(s, i + 1, stop, m, (acc % 7 + byteGet(s, i + 7)) % 7)
''', [('wrap(lit("abcdefghijklmnopqrst"), 0, 18446744073709551615, 100, 0)', 3)]),
    ('accumulator guard before the header', '''
partial def before(s: Bytes, i: u64, stop: u64, acc: u64) : u64 :=
  if acc > 5 then 100 + i % 50 else
  if i >= stop || i >= byteLen(s) then acc else
  before(s, i + 1, stop, acc % 1000 + byteGet(s, i))
''', [('before(lit("\\t\\t\\t\\t"), 0, 4, 0)', 101)]),
    ('unchanging guards before the header', '''
partial def fixed(s: Bytes, i: u64, stop: u64, a: u64, b: u64, c: u64, acc: u64) : u64 :=
  if a > 7 then 71 else
  if b > 7 then 72 else
  if c > 7 then 73 else
  if i >= stop || i >= byteLen(s) then acc else
  fixed(s, i + 1, stop, a, b, c, (acc % 7 + byteGet(s, i)) % 7)
''', [('fixed(lit("abcdefgh"), 0, 8, 1, 1, 9, 0)', 73), ('fixed(lit("abcdefgh"), 0, 8, 9, 1, 9, 0)', 71),
      ('fixed(lit("abcdefgh"), 0, 8, 1, 1, 1, 0)', 6)]),
    ('counter guard before the header holds only at the limit', '''
partial def atLimit(s: Bytes, i: u64, stop: u64, k: u64) : u64 :=
  if Bit.add(i, 3) > 10 then 100 + i % 50 else
  if i >= stop then 200 else
  if i >= byteLen(s) then 300 else
  atLimit(s, Bit.add(i, 1), stop, Bit.xor(k, byteGet(s, i)))
''', [('atLimit(lit("abcdefghijklmnop"), 0, 8, 1)', 108), ('atLimit(lit("abcdefghijklmnop"), 0, 7, 1)', 200),
      ('atLimit(lit("ab"), 0, 8, 1)', 300), ('atLimit(lit("ab"), 9, 0, 1)', 109)]),
    ('length guard before the header holds only at the limit', '''
partial def nearEnd(s: Bytes, i: u64, stop: u64, acc: u64, k: u64, j: u64) : u64 :=
  if Bit.mul(1, i) > byteLen(s) then 40 else
  if Bit.add(2, i) >= byteLen(s) then Bit.sub(i, stop) else
  if i > stop || i >= byteLen(s) then k else
  if Bit.add(2, 2) > 31 then acc else
  nearEnd(s, Bit.add(i, 8), stop, j % 97, k, Bit.add(acc, 63))
''', [('nearEnd(lit("abcdefgh"), 0, 0, 1, 5, 7)', 8), ('nearEnd(lit("abcdefghijklmnopqrst"), 0, 3, 1, 5, 7)', 5)]),
    ('parameter guard before the header holds only at the limit', '''
partial def sumGuard(s: Bytes, i: u64, stop: u64, k: u64) : u64 :=
  if Bit.add(k, i) > 64 then Bit.and(i, 15) else
  if Bit.add(k, k) > 200 then k else
  if i >= stop then Bit.mul(stop, 2) else
  if i >= byteLen(s) then Bit.add(stop, 200) else
  let v := byteGet(s, i);
  sumGuard(s, Bit.add(i, 1), stop, k)
''', [('sumGuard(lit("abc"), 0, 1, 64)', 1), ('sumGuard(lit("abc"), 0, 1, 63)', 2), ('sumGuard(lit("abc"), 0, 9, 7)', 209)]),
    ('let before the header', '''
partial def ahead(s: Bytes, i: u64, stop: u64, acc: u64) : u64 :=
  let j := Bit.add(i, 3);
  if acc = 1000 then 5 else
  if j > byteLen(s) then acc % 97 + 100 else
  if i >= stop || i >= byteLen(s) then acc else
  ahead(s, i + 1, stop, (acc % 7 + byteGet(s, i) + j % 50) % 97)
''', [('ahead(lit("abcdefghijkl"), 0, 8, 0)', 17), ('ahead(lit("abcdefgh"), 0, 8, 0)', 113)]),
    ('several lets before the header', '''
partial def lets(s: Bytes, stop: u64, k: u64, i: u64) : u64 :=
  if i > 3 then Bit.add(k, 10) else
  if i >= stop then k else
  let v1 := stop;
  let v2 := Bit.and(31 % 2, 255);
  if stop % 16 > v1 then stop % 4 else
  if byteLen(s) < 255 then i % 16 else
  lets(s, stop, k, i)
''', [('lets(lit("abc"), 18446744073709551615, 1, 2)', 2)]),
    ('literal passed for a parameter kept in an XMM register', '''
partial def literal(s: Bytes, i: u64, stop: u64, acc: u64, k: u64) : u64 :=
  if i >= stop || stop % 10 > 16 then Bit.sub(k, 16) else
  if Bit.add(i, 2) >= byteLen(s) then k else
  let v := byteGet(s, Bit.add(i, 2));
  literal(s, Bit.add(i, 1), stop, 10, acc)
''', [('literal(lit("abcdefghijklmnopqrst"), 0, 3, 17592186044416, 17592186044417)', MASK - 5)]),
    ('parameters in XMM registers trade places', '''
partial def trade(s: Bytes, stop: u64, acc: u64, j: u64, i: u64, k: u64) : u64 :=
  if i >= stop then k else
  if Bit.sub(i, 7) > 31 || stop % 3 >= byteLen(s) then trade(s, stop, acc, j, Bit.add(i, 1), acc) else
  if stop % 97 > byteLen(s) then Bit.add(stop, 2) else
  trade(s, stop, acc, Bit.add(i, 1), Bit.add(i, 1), j)
''', [('trade(lit("abcdefghijklmnopqrst"), 20, 17592186044417, 5, 5, 64)', 19)]),
    ('scaled index restarted from another counter', '''
partial def mark(m: MutBytes, i: u64, j: u64) : u64
  requires byteLen(m) >= 168
:=
  if i >= 3 then 0 else
  if j >= 3 then mark(m, i + 1, i + 1) else
  let a := byteSet64(m, i * 56, Bit.add(byteGet64(m, i * 56), 1));
  let b := byteSet64(m, j * 56, Bit.add(byteGet64(m, j * 56), 10));
  mark(m, i, j + 1)
partial def marks(n: u64) : u64 :=
  let z := byteBuf(168);
  let r := mark(byteBufMutBytes(z), n, n);
  let v := Bit.add(Bit.mul(Bit.add(Bit.mul(byteBufGet64(z, 0), 100), byteBufGet64(z, 7)), 100), byteBufGet64(z, 14));
  let d := byteBufDrop(z);
  v
''', [('marks(0)', 132231)]),
]


class Gen:
    """A random self-tail loop as a small tree that both Fire and Python can run."""
    LITS = (0, 1, 2, 3, 5, 7, 8, 9, 10, 16, 31, 40, 63, 64, 100, 127, 128, 200, 255)
    BIG = LITS + (1 << 20, 1 << 32, (1 << 41) - 1, MASK)

    def __init__(self, rng: random.Random):
        self.r = rng
        self.lets = 0

    def atom(self, vs):
        return ('v', self.r.choice(vs)) if self.r.random() < .8 else ('l', self.r.choice(self.LITS))

    def expr(self, vs, depth):
        r = self.r
        if depth == 0 or r.random() < .35:
            return self.atom(vs)
        op, own, lits = r.choices(
            [('add', .3, self.LITS), ('sub', .4, self.LITS), ('mul', 0, (2, 3, 4, 5, 7, 8, 9, 56)),
             ('mod', 0, (2, 3, 4, 7, 8, 10, 16, 97)), ('and', 0, (1, 3, 7, 15, 255)), ('shr', 0, (1, 2, 3, 4))],
            (40, 15, 13, 17, 8, 7))[0]
        a = self.expr(vs, depth - 1)
        return (op, a, self.expr(vs, depth - 1) if r.random() < own else ('l', r.choice(lits)))

    def compare(self, vs):
        r = self.r
        k = r.random()
        x = self.expr(vs, 1)
        if k < .3:
            return ('>', x, ('l', r.choice(self.BIG)))
        if k < .6:
            return (r.choice(('>', '>=')), x, ('len',))
        if k < .7:
            return (r.choice(('<', '<=')), ('len',), ('l', r.choice(self.LITS)))
        return (r.choice(('<', '<=', '=', '!=') if k < .8 else ('>', '>=')), x, self.atom(vs))

    def cond(self, vs):
        c = self.compare(vs)
        while self.r.random() < .25:
            c = (self.r.choice(('||', '||', '&&')), c, self.compare(vs))
        return c

    def tail(self, ps, vs):
        args = []
        for p in ps:
            k = self.r.random()
            if p == 'i':
                args.append(('add', ('v', 'i'), ('l', self.r.choice((1, 1, 1, 1, 2, 3, 8)))) if k < .8
                            else ('v', 'i') if k < .9 else self.expr(vs, 1))
            elif p == 'stop':
                args.append(('v', p) if k < .85 else self.expr(vs, 1))
            elif p == 'j' and k < .5:
                args.append(('add', ('v', self.r.choice('ij')), ('l', 1)))
            else:
                args.append(('v', p) if k < .6 else self.expr(vs, 2))
        return ('tail', args)

    def bind(self, value, vs, rest):
        self.lets += 1
        name = f'v{self.lets}'
        return ('let', name, value, rest(vs + [name]))

    def body(self, ps, vs, n):
        r = self.r
        if n == 0:
            return self.tail(ps, vs)
        k = r.random()
        if k < .22:
            return self.bind(self.expr(vs, 2), vs, lambda w: self.body(ps, w, n - 1))
        if k < .65:
            out = ('ret', self.expr(vs, 1)) if k < .55 else self.tail(ps, vs)
            return ('if', self.cond(vs), out, self.body(ps, vs, n - 1))
        x = r.choice((('v', 'i'), ('v', 'i'), ('add', ('v', 'i'), ('l', r.choice((1, 2, 7)))), self.expr(vs, 1)))
        guard = ('>=', x, ('len',))
        if r.random() < .3:
            more = self.compare(vs)
            guard = ('||', guard, more) if r.random() < .5 else ('||', more, guard)
        return ('if', guard, ('ret', self.expr(vs, 1)),
                self.bind(('get', x), vs, lambda w: self.body(ps, w, n - 1)))

    def loop(self, leading):
        r = self.r
        ps = ['i', 'stop'] + r.sample(('acc', 'k', 'j'), r.choice((1, 1, 2, 2, 3)))
        if r.random() < .3:
            r.shuffle(ps)
        header = (r.choice(('>=', '>=', '>')), ('v', 'i'), ('v', 'stop'))
        if r.random() < .4:
            more = self.compare(ps)
            header = ('||', header, more) if r.random() < .6 else ('||', more, header)
        b = ('if', header, ('ret', self.expr(ps, 1)), self.body(ps, ps, r.choice((1, 2, 2, 3, 3, 4))))
        for _ in range(r.choice((0, 0, 0, 1, 1, 2))):
            if r.random() < .35:
                self.lets += 1
                b = ('let', f'v{self.lets}', self.expr(ps, 1), b)
            else:
                b = ('if', self.compare(ps), ('ret', self.expr(ps, 1)), b)
        if leading:
            other = r.choice((('l', r.choice((1, 2, 3, 5, 8))), ('v', r.choice(ps[1:])),
                              ('mul', ('v', r.choice(ps)), ('l', r.choice((2, 3, 8))))))
            bound = r.choice((('l', r.choice((3, 5, 8, 10, 16, 40, 64))), ('len',), ('v', r.choice(ps[1:]))))
            guard = (r.choice(('>', '>=')), (r.choice(('add', 'add', 'mul')), ('v', 'i'), other), bound)
            b = ('if', guard, ('ret', self.expr(ps, 1)), b)
        return ps, b


def fire(e) -> str:
    k = e[0]
    if k in 'lv':
        return str(e[1])
    if k == 'len':
        return 'byteLen(s)'
    if k == 'get':
        return f'byteGet(s, {fire(e[1])})'
    if k in ('add', 'sub', 'mul', 'and', 'shr'):
        return f'Bit.{k}({fire(e[1])}, {fire(e[2])})'
    if k in ('||', '&&'):
        return f'({fire(e[1])}) {k} ({fire(e[2])})'
    if k == 'mod':
        return f'({fire(e[1])}) % {fire(e[2])}'
    return f'{fire(e[1])} {k} {fire(e[2])}'


def fire_body(b, name) -> str:
    if b[0] == 'ret':
        return fire(b[1])
    if b[0] == 'tail':
        return f'{name}(s, {", ".join(map(fire, b[1]))})'
    if b[0] == 'let':
        return f'let {b[1]} := {fire(b[2])};\n  {fire_body(b[3], name)}'
    return f'if {fire(b[1])} then {fire_body(b[2], name)} else\n  {fire_body(b[3], name)}'


ARITH = {
    'add': lambda a, b: (a + b) & MASK, 'sub': lambda a, b: (a - b) & MASK, 'mul': lambda a, b: (a * b) & MASK,
    'mod': lambda a, b: a % b, 'and': lambda a, b: a & b, 'shr': lambda a, b: a >> b,
    '>': lambda a, b: a > b, '>=': lambda a, b: a >= b, '<': lambda a, b: a < b, '<=': lambda a, b: a <= b,
    '=': lambda a, b: a == b, '!=': lambda a, b: a != b,
}


def value(e, env, data):
    k = e[0]
    if k == 'l':
        return e[1]
    if k == 'v':
        return env[e[1]]
    if k == 'len':
        return len(data)
    if k == 'get':
        return data[value(e[1], env, data)]
    if k == '||':
        return value(e[1], env, data) or value(e[2], env, data)
    if k == '&&':
        return value(e[1], env, data) and value(e[2], env, data)
    return ARITH[k](value(e[1], env, data), value(e[2], env, data))


def interpret(ps, body, args, data):
    """The result, or None when the loop runs past STEP_CAP iterations."""
    env = dict(zip(ps, args))
    for _ in range(STEP_CAP):
        x = body
        while x[0] != 'tail':
            if x[0] == 'ret':
                return value(x[1], env, data)
            if x[0] == 'let':
                env[x[1]] = value(x[2], env, data)
                x = x[3]
            else:
                x = x[2] if value(x[1], env, data) else x[3]
        env = dict(zip(ps, [value(a, env, data) for a in x[1]]))
    return None


def random_loop(seed: int):
    rng = random.Random(seed)
    ps, body = Gen(rng).loop(leading=seed % 2 == 1)
    name = f'f{seed}'
    src = f'partial def {name}(s: Bytes, {", ".join(p + ": u64" for p in ps)}) : u64 :=\n  {fire_body(body, name)}\n'
    cases = []
    for _ in range(16):
        n = rng.choice((0, 1, 2, 3, 7, 8, 9, 16, 20, 33, 64))
        text = ''.join(rng.choice('\0\t 09az~') for _ in range(n))
        args = [rng.choice((0, 0, 0, 1, 2, 5, MASK - 3)) if p == 'i'
                else rng.choice((0, 1, 3, n, n, n, max(n - 1, 0), n + 1, 64, 1 << 44, MASK - 1, MASK)) if p == 'stop'
                else rng.choice((0, 1, 2, 3, 5, 8, 9, 17, 40, 64, 100, 1 << 44, (1 << 44) + 1, 1 << 63, MASK - 7, MASK))
                for p in ps]
        want = interpret(ps, body, args, text.encode())
        if want is not None:
            shown = text.replace('\0', '\\0').replace('\t', '\\t')
            cases.append((f'{name}(lit("{shown}"), {", ".join(map(str, args))})', want))
    return src, cases


def variants():
    """(label, build arguments, run prefix) for each architecture this host can run."""
    system, machine = platform.system(), platform.machine()
    native = 'arm64' if machine in ('arm64', 'aarch64') else 'x64'
    found = [(native, [], [])]
    if system == 'Darwin' and native == 'arm64':
        if subprocess.run(['arch', '-x86_64', '/usr/bin/true'], capture_output=True).returncode == 0:
            found.append(('x64', ['--target', 'macos-x64'], ['arch', '-x86_64']))
    elif system == 'Linux' and shutil.which('zig'):
        other, cpu = ('arm64', 'aarch64') if native == 'x64' else ('x64', 'x86_64')
        qemu = shutil.which(f'qemu-{cpu}') or shutil.which(f'qemu-{cpu}-static')
        if qemu:
            found.append((other, ['--target', f'linux-{other}'], [qemu]))
    return found


def check(firec: Path, work: Path, name: str, src: str, cases, variant) -> tuple[list[str], list[str]]:
    """(failures, known ARM64 miscompiles) of one program on one architecture."""
    arch, build_args, prefix = variant
    path, exe = work / f'{name}-{arch}.fire', work / f'{name}-{arch}'
    path.write_text(src + ''.join(f'#eval {call}\n' for call, _ in cases))
    built = subprocess.run([str(firec), 'build', str(path), '-o', str(exe), *build_args],
                           capture_output=True, text=True, timeout=300)
    if built.returncode:
        return [f'{arch} {name}: build failed: {built.stderr.strip()[-300:]}\n{src}'], []
    try:
        ran = subprocess.run([*prefix, str(exe)], capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return [f'{arch} {name}: does not terminate\n{src}'], []
    lines = ran.stdout.splitlines()
    bad, known = [], []
    for (call, want), line in zip(cases, lines):
        got = line.rsplit(' = ', 1)[-1]
        if got != str(want):
            listed = arch == 'arm64' and call.startswith(tuple(f'f{s}(' for s in ARM64_KNOWN_WRONG))
            (known if listed else bad).append(f'{call} = {want}, got {got}')
    if ran.returncode or len(lines) != len(cases):
        bad.append(f'exit {ran.returncode} after {len(lines)} of {len(cases)} results')
    return [f'{arch} {name}: ' + '; '.join(bad[:3]) + '\n' + src] if bad else [], known


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--firec', type=Path, default=ROOT / 'firec', help='compiler launcher to test')
    parser.add_argument('--loops', type=int, default=240, help='number of random loops')
    parser.add_argument('--seed', type=int, default=0, help='first random seed')
    args = parser.parse_args()

    # One file per named case, eight random loops per file.
    jobs = [(f'named{n}', f'-- {why}{src}', cases) for n, (why, src, cases) in enumerate(NAMED)]
    for first in range(args.seed, args.seed + args.loops, 8):
        batch = [random_loop(s) for s in range(first, min(first + 8, args.seed + args.loops))]
        jobs.append((f'random{first}', '\n'.join(src for src, _ in batch), [c for _, cs in batch for c in cs]))
    targets = variants()
    runs = [(job, v) for v in targets for job in jobs]
    (ROOT / '.fire-build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='loop-probe-') as td:
        with ThreadPoolExecutor(max_workers=os.cpu_count() or 2) as pool:
            results = list(pool.map(lambda r: check(args.firec, Path(td), *r[0], r[1]), runs))
    failures = [f for bad, _ in results for f in bad]
    known = sorted({k.split('(', 1)[0] for _, ks in results for k in ks})
    for failure in failures:
        print('FAIL:', failure, file=sys.stderr)
    if known:
        print(f'KNOWN: the ARM64 backend still miscompiles {", ".join(known)} (ARM64_KNOWN_WRONG)')
    arches = ' + '.join(v[0] for v in targets)
    total = sum(len(cases) for _, _, cases in jobs)
    if failures:
        print(f'FAIL: loop probe regressions: {len(failures)} of {len(runs)} programs wrong ({arches})')
        return 1
    print(f'PASS: loop probe regressions ({len(NAMED)} named and {args.loops} random loops, {total} calls, on {arches})')
    return 0


if __name__ == '__main__':
    sys.exit(main())
