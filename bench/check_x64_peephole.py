#!/usr/bin/env python3
"""Random scalar functions, compiled and compared with their value in Python.

This covers code outside the register loops: stores and reloads of frame slots, conditions
that jump directly, and self-calls that permute their parameters (proofs/X64Peephole.lean).
`--reference` uses the same code, so it is not an oracle here and Python is.
usage: check_x64_peephole.py [--seed N] [--batches N] [--functions N] [--arm64]

It found that a loop which resets a floating-point parameter, or one that is only passed
on, to a constant kept the old value on x86-64 (`constant` below), and that ARM64 wrote
floating-point parameters before later arguments had read them (`exchange`). Both were
wrong in 0.0.3.12.
"""
import argparse
import os
import struct
import platform
import random
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = str(ROOT / ('firec.cmd' if os.name == 'nt' else 'firec'))
M = 2**64 - 1
CONSTANTS = [0, 1, 2, 3, 7, 63, 64, 127, 128, 255, 256, 2**31 - 1, 2**31, 2**32 - 1, 2**32, 2**63, M]
BINARY = {
    'Bit.add': lambda a, b: (a + b) & M, 'Bit.sub': lambda a, b: (a - b) & M, 'Bit.mul': lambda a, b: (a * b) & M,
    'Bit.xor': lambda a, b: a ^ b, 'Bit.and': lambda a, b: a & b, 'Bit.or': lambda a, b: a | b,
}
COMPARE = {'<': lambda a, b: a < b, '<=': lambda a, b: a <= b, '>': lambda a, b: a > b,
           '>=': lambda a, b: a >= b, '=': lambda a, b: a == b, '!=': lambda a, b: a != b}
# Not inlined and not a register loop, so its result comes back through a slot.
PRELUDE = '''partial def opaque(a: u64, n: u64) : u64 := if n = 0 then a else Bit.add(opaque(Bit.xor(a, n), n - 1), 1)
'''


def opaque(a: int, n: int) -> int:
    return a if n == 0 else (opaque(a ^ n, n - 1) + 1) & M


class Function:
    def __init__(self, rng: random.Random, number: int):
        self.r, self.number, self.names = rng, number, 0
        self.params = [f'p{i}' for i in range(rng.randrange(2, 7))]
        self.kind = rng.choice(['plain', 'plain', 'loop'])
        self.body = self.expr(self.params, rng.choice([3, 4, 5]))
        if self.kind == 'loop':                      # `n` counts down, the rest is permuted
            self.turn = self.step(rng.choice([0, 1, 1, 2]))

    def step(self, depth):
        """A tree of conditions whose leaves call the function again or stop."""
        if depth and self.r.random() < .8:
            c = self.cond(self.params, 2)
            a, b = self.step(depth - 1), self.step(depth - 1)
            return f'(if {c[0]} then {a[0]} else {b[0]})', lambda e: a[1](e) if c[1](e) else b[1](e)
        if depth == 0 and self.r.random() < .2:
            a = self.expr(self.params, 1)
            return a[0], lambda e: (True, a[1](e))
        args = [self.expr(self.params, self.r.choice([0, 0, 0, 1])) for _ in self.params]
        call = ', '.join(a[0] for a in args)
        return f'f{self.number}({call}, n - 1)', lambda e: (False, dict(zip(self.params, [a[1](e) for a in args])))

    # An expression is (text, function of the environment).
    def atom(self, names):
        if self.r.random() < .25:
            k = self.r.choice(CONSTANTS)
            return str(k), lambda e: k
        n = self.r.choice(names)
        return n, lambda e: e[n]

    def expr(self, names, depth):
        k = self.r.random()
        if depth <= 0 or k < .08:
            return self.atom(names)
        if k < .45:
            op = self.r.choice(list(BINARY))
            a = self.expr(names, depth - 1)
            b = a if self.r.random() < .12 else self.expr(names, depth - self.r.choice([1, 2, 9]))
            f = BINARY[op]
            return f'{op}({a[0]}, {b[0]})', lambda e: f(a[1](e), b[1](e))
        if k < .55:
            a, s = self.expr(names, depth - 1), self.r.randrange(64)
            op, f = self.r.choice([('Bit.shl', lambda x: (x << s) & M), ('Bit.shr', lambda x: x >> s)])
            return f'{op}({a[0]}, {s})', lambda e: f(a[1](e))
        if k < .66:
            a, n = self.expr(names, depth - 1), self.r.randrange(4)
            return f'opaque({a[0]}, {n})', lambda e: opaque(a[1](e), n)
        if k < .82:
            self.names += 1
            x = f'x{self.names}'
            a = self.expr(names, depth - 1)
            b = self.expr([*names, x, x, x], depth - 1)
            return f'(let {x} := {a[0]}; {b[0]})', lambda e: b[1]({**e, x: a[1](e)})
        c, a, b = self.cond(names, 3), self.expr(names, depth - 1), self.expr(names, depth - 1)
        return f'(if {c[0]} then {a[0]} else {b[0]})', lambda e: a[1](e) if c[1](e) else b[1](e)

    def cond(self, names, depth):
        k = self.r.random()
        if depth <= 0 or k < .35:
            op = self.r.choice(list(COMPARE))
            a, b = self.expr(names, self.r.choice([0, 1])), self.expr(names, self.r.choice([0, 0, 1]))
            f = COMPARE[op]
            return f'{a[0]} {op} {b[0]}', lambda e: f(a[1](e), b[1](e))
        a = self.cond(names, depth - 1)
        if k < .5:
            return f'!({a[0]})', lambda e: not a[1](e)
        b = self.cond(names, depth - 1)
        if k < .75:
            return f'(({a[0]}) && ({b[0]}))', lambda e: a[1](e) and b[1](e)
        return f'(({a[0]}) || ({b[0]}))', lambda e: a[1](e) or b[1](e)

    def fire(self):
        ps = ', '.join(f'{p}: u64' for p in self.params)
        if self.kind == 'plain':
            return f'partial def f{self.number}({ps}) : u64 :=\n  {self.body[0]}\n'
        return (f'partial def f{self.number}({ps}, n: u64) : u64 :=\n'
                f'  if n = 0 then {self.body[0]} else {self.turn[0]}\n')

    def value(self, args):
        env, turns = dict(zip(self.params, args)), args[len(self.params)] if self.kind == 'loop' else 0
        for _ in range(turns):
            stop, env = self.turn[1](env)
            if stop:
                return env
        return self.body[1](env)

    def calls(self):
        out = []
        for _ in range(4):
            args = [self.r.choice([self.r.choice(CONSTANTS), self.r.getrandbits(64), self.r.randrange(9)]) for _ in self.params]
            out.append(args + ([self.r.randrange(6)] if self.kind == 'loop' else []))
        return out


def bits(x: float) -> int:
    return struct.unpack('<Q', struct.pack('<d', x))[0]


class Inexact(Exception):
    pass


class FloatLoop:
    """A loop over floating-point parameters. Values stay exact integers, so that a fused
    multiply-add and two rounded operations agree, and there is no NaN to choose bits for."""
    OPS = {'Float.add': lambda a, b: a + b, 'Float.sub': lambda a, b: a - b, 'Float.mul': lambda a, b: a * b}

    def __init__(self, rng: random.Random, number: int):
        self.r, self.number = rng, number
        self.params = [f'x{i}' for i in range(rng.randrange(2, 6))]
        self.lets = [(f'w{i}', self.expr(self.params, rng.choice([0, 1, 1, 2]))) for i in range(rng.choice([0, 0, 1, 2]))]
        names = self.params + [w for w, _ in self.lets]
        self.args = [self.expr(names, rng.choice([0, 0, 1, 1, 2])) for _ in self.params]
        self.last = self.expr(self.params, 2)

    def expr(self, names, depth):
        if depth == 0:
            if self.r.random() < .2:
                k = float(self.r.randrange(-3, 6))
                return str(bits(k)), lambda e: k
            n = self.r.choice(names)
            return n, lambda e: e[n]
        op = self.r.choice(['Float.add', 'Float.add', 'Float.sub', 'Float.mul'])
        a, b, f = self.expr(names, depth - 1), self.expr(names, self.r.choice([0, depth - 1])), self.OPS[op]

        def value(e):
            v = f(a[1](e), b[1](e))
            if abs(v) > 2**52:
                raise Inexact
            return v + 0.0 if v else 0.0 * (1 if str(v)[0] != '-' else -1)
        return f'{op}({a[0]}, {b[0]})', value

    def fire(self):
        ps = ', '.join(f'{p}: u64' for p in self.params)
        lets = ''.join(f'  let {w} := {a[0]};\n' for w, a in self.lets)
        return (f'partial def f{self.number}({ps}, n: u64) : u64 :=\n  if n = 0 then {self.last[0]} else\n{lets}'
                f"  f{self.number}({', '.join(a[0] for a in self.args)}, n - 1)\n")

    def value(self, args):
        env = {p: struct.unpack('<d', struct.pack('<Q', a))[0] for p, a in zip(self.params, args)}
        for _ in range(args[-1]):
            e = dict(env)
            for w, a in self.lets:
                e[w] = a[1](e)
            env = {p: a[1](e) for p, a in zip(self.params, self.args)}
        return bits(self.last[1](env))

    def calls(self):
        out = []
        for turns in (1, 2, 3, 5):
            args = [bits(float(self.r.randrange(-4, 9))) for _ in self.params] + [turns]
            try:
                self.value(args)
            except Inexact:
                continue
            out.append(args)
        return out


# Conditions of the theorems, as small programs with known values.
FIXED = [('''partial def readTwice(a: u64, n: u64) : u64 := let x := Bit.xor(opaque(a, n), n); Bit.mul(x, x)
#eval readTwice(5, 3)
''', [((opaque(5, 3) ^ 3) ** 2) & M]), ('''partial def swap(a: u64, b: u64, c: u64, n: u64) : u64 :=
  if n = 0 then Bit.add(Bit.mul(a, 10000), Bit.add(Bit.mul(b, 100), c)) else if a = 99 then opaque(a, b) else swap(b, c, a, n - 1)
#eval swap(1, 2, 3, 1)
#eval swap(1, 2, 3, 2)
''', [20301, 30102]), ('''partial def constant(a: u64, b: u64, n: u64) : u64 := if n = 0 then b else constant(5, a, n - 1)
partial def float(x: u64, acc: u64, n: u64) : u64 := if n = 0 then acc else float(4607182418800017408, Float.add(acc, x), n - 1)
#eval constant(7, 63, 1)
#eval constant(7, 63, 2)
#eval float(4611686018427387904, 0, 2)
''', [7, 5, 4613937818241073152]), ('''partial def exchange(x: u64, y: u64, n: u64) : u64 := if n = 0 then Float.sub(x, y) else exchange(y, x, n - 1)
#eval exchange(4617315517961601024, 4611686018427387904, 1)
#eval exchange(4617315517961601024, 4611686018427387904, 2)
''', [bits(-3.0), bits(3.0)])]


def run_arm64(work: Path, text: str) -> list[int]:
    """The Linux ARM64 backend under qemu-user."""
    obj, exe = work / 'main.o', work / 'main'
    r = subprocess.run([str(ROOT / '.fire-build/firec'), '--linux-arm64'], input=text.encode(), capture_output=True)
    if r.returncode or not r.stdout:
        raise AssertionError(f'build failed: {r.stderr[-600:]}')
    obj.write_bytes(r.stdout)
    subprocess.run(['aarch64-linux-gnu-gcc', '-static', obj, *(ROOT / 'runtime' / f'{n}.c' for n in ('os', 'heap', 'float')),
                    '-lm', '-pthread', '-o', exe], check=True, capture_output=True)
    r = subprocess.run(['qemu-aarch64', str(exe)], capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise AssertionError(f'exit status {r.returncode}')
    return [int(line.rsplit(' = ', 1)[1]) for line in r.stdout.splitlines()]


def run(work: Path, text: str) -> list[int]:
    src, exe = work / 'main.fire', work / ('main.exe' if os.name == 'nt' else 'main')
    src.write_text(text)
    r = subprocess.run([FIREC, 'build', str(src), '-o', str(exe)], cwd=ROOT, capture_output=True, text=True)
    if r.returncode:
        raise AssertionError(f'build failed: {r.stderr[-600:]}')
    r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise AssertionError(f'exit status {r.returncode}')
    return [int(line.rsplit(' = ', 1)[1]) for line in r.stdout.splitlines()]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--batches', type=int, default=6)
    ap.add_argument('--functions', type=int, default=30)
    ap.add_argument('--arm64', action='store_true', help='test the Linux ARM64 backend with qemu-aarch64')
    args = ap.parse_args()
    execute, machine = (run_arm64, 'Linux arm64 (qemu)') if args.arm64 else (run, f'{platform.system()} {platform.machine()}')
    calls = 0
    with tempfile.TemporaryDirectory(prefix='fire-peephole-') as scratch:
        for text, want in FIXED:
            got = execute(Path(scratch), PRELUDE + text)
            assert got == want, f'{text}\n{got} instead of {want}'
        for batch in range(args.batches):
            rng = random.Random(f'{args.seed}/{batch}')
            fs = []
            while len(fs) < args.functions:          # a frame holds at most 4080 bytes
                f = rng.choice([Function, Function, FloatLoop])(rng, len(fs))
                if len(f.fire()) < 900:
                    fs.append(f)
            jobs = [(f, c) for f in fs for c in f.calls()]
            text = PRELUDE + ''.join(f.fire() for f in fs)
            text += ''.join(f"#eval f{f.number}({', '.join(map(str, c))})\n" for f, c in jobs)
            got = execute(Path(scratch), text)
            assert len(got) == len(jobs), f'{len(got)} results for {len(jobs)} calls'
            for (f, c), g in zip(jobs, got):
                want = f.value(c)
                assert g == want, f'seed {args.seed} batch {batch}: f{f.number}{tuple(c)} = {g}, expected {want}\n{f.fire()}'
            calls += len(jobs)
    print(f'{len(FIXED)} fixed programs and {args.batches * args.functions} random functions ({calls} calls) '
          f'OK on {machine}')


if __name__ == '__main__':
    main()
