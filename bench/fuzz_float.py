#!/usr/bin/env python3
"""Random loops over tables of floating-point numbers against a Python model, on x86-64 and ARM64.

Each loop has an outer and an inner counter and reads and writes two byte buffers at products such as
`i * 56 + 24` and `j * 40`: the shape of n-body, matrix and grid programs. It has what such loops have
in practice: neighbouring differences, a second name for a value, stores that hit what was read before,
steps other than 1, branches in the middle, integer and narrow stores next to floats, literals, a row
width that is a parameter, and up to two sums that the loop carries and may swap. Python evaluates the same steps, so the test does not depend on --reference.

usage: fuzz_float.py [--seed N] [--batches N] [--loops N] [--arm64] [--firec PATH] [--keep DIR]
"""
import argparse
import math
import platform
import random
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
RUNTIME = [ROOT / 'runtime' / f'{n}.c' for n in ('os', 'heap', 'float')]
M = (1 << 64) - 1
SIZE = 512
HALF = 4602678819172646912                          # the bits of 0.5
PRE = f'''partial def fill(v: MutBytes, i: u64, x: u64) : u64
  requires byteLen(v) = {SIZE} && x < 101
:= if i >= {SIZE // 8} then 0 else
  let z := byteSet64(v, i * 8, Float.div(Float.fromU64(x), Float.fromU64(64)));
  fill(v, i + 1, (x * 7 + 3) % 101)

partial def hash(v: Bytes, i: u64, h: u64) : u64 :=
  if i >= byteLen(v) then h else hash(v, i + 1, Bit.mul(Bit.xor(h, byteGet(v, i)), 1099511628211))

partial def print(s: Bytes) : u64 uses [Io] :=
  try Io.write(Io.stdout, s) catch Io.Denied then 0 catch Io.Invalid then 0 catch Io.Failure then 0
'''


class Skip(Exception):
    """The model met an infinity or a NaN, whose bits differ between processors, or a long loop."""


def number(bits: int) -> float:
    return struct.unpack('<d', struct.pack('<Q', bits))[0]


def bits(x: float) -> int:
    if not math.isfinite(x):
        raise Skip
    return struct.unpack('<Q', struct.pack('<d', x))[0]


def binary(op):
    def f(a: int, b: int) -> int:
        x, y = number(a), number(b)
        if not (math.isfinite(x) and math.isfinite(y)):
            raise Skip
        try:
            return bits(op(x, y))
        except (OverflowError, ZeroDivisionError):
            raise Skip from None
    return f


def root(a: int) -> int:
    x = number(a)
    if not math.isfinite(x) or x < 0:
        raise Skip
    return bits(math.sqrt(x))


def compare(a: int, b: int) -> int:
    x, y = number(a), number(b)
    if not (math.isfinite(x) and math.isfinite(y)):
        raise Skip
    return 0 if x < y else 1 if x == y else 2


def store(m: bytearray, at: int, width: int, x: int) -> int:
    m[at:at + width] = (x & (1 << 8 * width) - 1).to_bytes(width, 'little')
    return x


MODEL = {'add': binary(lambda x, y: x + y), 'sub': binary(lambda x, y: x - y), 'mul': binary(lambda x, y: x * y),
         'div': binary(lambda x, y: x / y), 'neg': lambda a: a ^ 1 << 63, 'sqrt': root, 'cmp': compare, 'store': store,
         'load': lambda m, at, w: int.from_bytes(m[at:at + w], 'little'), 'whole': lambda n: bits(float(n))}


class Loop:
    """Every part is a pair: the text in Fire and the text in Python."""

    def __init__(s, r: random.Random, name: str):
        s.r, s.name, s.k = r, name, 0
        s.sums = r.choice([[], [], ['s'], ['s', 't']])
        s.width = r.random() < .4                   # whether it has a parameter w = 7, the width of a row
        s.stride = r.choice([[56], [56], [56, 24], [56, 40, 24, 8], [8], [64, 32]])
        first, st = r.random() < .8, r.choice(['i + 1', 'i + 2', '0', '1'])
        done = ('s', 'return s') if s.sums else ('0', 'return 0')
        s.first = ''.join(', 0' for _ in s.sums) + (', 7' if s.width else '')
        stop = r.choice([('i >= 4', 'i >= 4'), ('i >= 4', 'i >= 4'), ('i > 3', 'i > 3')])
        nxt = s.call('i + 1', (st, st), [(v, v) for v in s.sums])
        body = s.body([(v, v) for v in s.sums], 2)
        if first:
            tree = ('if', stop, ('leave', done), ('if', ('j >= 4', 'j >= 4'), nxt, body))
        else:
            tree = ('if', ('j >= 4', 'j >= 4'), ('if', ('i >= 3', 'i >= 3'), ('leave', done), nxt), ('if', stop, ('leave', done), body))
        head = '  let dt := 4576918229304087675;\n' if r.random() < .3 else ''
        s.fire = (f'partial def {name}(m: MutBytes, b: Bytes, i: u64, j: u64{"".join(f", {v}: u64" for v in s.sums + ["w"] * s.width)}) : u64\n'
                  f'  requires byteLen(m) = {SIZE} && byteLen(b) = {SIZE}\n:=\n{head}{s.text(tree)}\n')
        s.python = 'def run(m, b):\n  i = j = s = t = n = 0\n  w = 7\n  while True:\n    n += 1\n    if n > 9000: raise Skip\n' + s.steps(tree, 4)

    def pick(s, *of):
        return s.r.choice(of)

    def at(s):
        """An index."""
        v, c = s.pick('i', 'i', 'j', 'j'), s.r.choice(s.stride)
        o = 'j' if v == 'i' else 'i'
        if s.width and s.r.random() < .5:           # row * width + column, in range by a mask
            x, y = s.pick((f'Bit.add(Bit.mul({v}, w), {o})', f'{v} * w + {o}'), (f'Bit.mul({v}, w)', f'{v} * w'),
                          (f'Bit.add({o}, Bit.mul({v}, w))', f'{v} * w + {o}'), (f'Bit.add(Bit.mul({v}, w), 3)', f'{v} * w + 3'))
            k = s.pick('', '', ' + 8')
            return f'Bit.and({x}, 31) * 8{k}', f'({y} & 31) * 8{k}'
        t, high = f'{v} * {c}', 3 * c
        if s.r.random() < .2:
            t, high = t + f' + {o} * 8', high + 24
        k = 8 * s.r.randrange(min(7, (SIZE - 8 - high) // 8 + 1))
        return (f'{t} + {k}' if k else t,) * 2

    def load(s, width=8):
        of, at, f = s.pick('m', 'm', 'm', 'b'), s.at(), {8: 'byteGet64', 4: 'byteGet32', 1: 'byteGet'}[width]
        return f'{f}({of}, {at[0]})', f'load({of}, {at[1]}, {width})'

    def expr(s, env, deep):
        r = s.r.random()
        if deep == 3 and r < .06:  # more nested than there are scratch registers
            x = s.expr(env, 0)
            for _ in range(s.r.randint(3, 9)):
                y, o = s.expr(env, 0), s.pick('add', 'sub', 'mul')
                x = f'Float.{o}({y[0]}, {x[0]})', f'{o}({y[1]}, {x[1]})'
            return x
        if deep == 0 or r < .25:
            r = s.r.random()
            if r < .06:
                v = s.pick('i', 'j')
                return f'Float.fromU64({v})', f'whole({v})'
            if r < .16:
                v = s.pick(HALF, 4607182418800017408, 4611686018427387904, 4591870180066957722, 4617315517961601024)
                return str(v), str(v)
            return s.load() if not env or s.r.random() < .6 else s.r.choice(env)
        if r < .31:
            x = s.expr(env, deep - 1)
            return f'Float.neg({x[0]})', f'neg({x[1]})'
        if r < .35:
            x = s.expr(env, 0)
            return f'Float.sqrt(Float.mul({x[0]}, {x[0]}))', f'sqrt(mul({x[1]}, {x[1]}))'
        x, y, o = s.expr(env, deep - 1), s.expr(env, deep - 1), s.pick('add', 'sub', 'sub', 'mul', 'mul', 'div')
        if o == 'div':
            y = f'Float.add(Float.mul({y[0]}, {y[0]}), {HALF})', f'add(mul({y[1]}, {y[1]}), {HALF})'
        return f'Float.{o}({x[0]}, {y[0]})', f'{o}({x[1]}, {y[1]})'

    def write(s, env):
        at, r, k = s.at(), s.r.random(), s.k
        s.k += 1
        if r < .2:
            w = s.pick(4, 4, 1)
            x = s.load(w)
            return 'let', f's{k}', (f'byteSet{"32" if w == 4 else ""}(m, {at[0]}, {x[0]})', f'store(m, {at[1]}, {w}, {x[1]})')
        if r < .3:
            x, y = s.load(), s.r.choice(env) if env else ('1', '1')
            return 'let', f's{k}', (f'byteSet64(m, {at[0]}, Bit.xor({x[0]}, {y[0]}) / 4)', f'store(m, {at[1]}, 8, ({x[1]} ^ {y[1]}) // 4)')
        e = s.expr(env, 1)
        if s.r.random() < .6:
            o = s.pick('add', 'sub')
            e = f'Float.{o}(byteGet64(m, {at[0]}), {e[0]})', f'{o}(load(m, {at[1]}, 8), {e[1]})'
        return 'let', f's{k}', (f'byteSet64(m, {at[0]}, Float.mul({e[0]}, {HALF}))', f'store(m, {at[1]}, 8, mul({e[1]}, {HALF}))')

    def test(s, env):
        r = s.r.random()
        if r < .25:
            o = s.pick('<', '=', '>=')
            return f'i {o} j', f'i {"==" if o == "=" else o} j'
        if r < .4:
            k = s.r.randrange(4)
            return f'j = {k}', f'j == {k}'
        if r < .5:
            x = s.load()
            return f'{x[0]} < 4611686018427387904', f'{x[1]} < 4611686018427387904'
        x, y, k = s.r.choice(env) if env and s.r.random() < .6 else s.load(), s.expr(env, 1), s.r.randrange(3)
        eq = s.r.random() < .5
        return f'Float.cmp({x[0]}, {y[0]}) {"=" if eq else "!="} {k}', f'cmp({x[1]}, {y[1]}) {"==" if eq else "!="} {k}'

    def call(s, i, j, x):
        return 'again', (i, i), j, x

    def body(s, env, deep):
        """Lets and stores, then either a branch or the next round."""
        env, out = list(env), []
        for _ in range(s.r.randrange(0 if deep < 2 else 1, 4)):
            if s.r.random() < .6:
                name, k = f'x{s.k}', s.r.random()
                s.k += 1
                if env and k < .15:
                    e = s.r.choice(env)             # another name for the same value
                elif env and k < .25:
                    c, a, z = s.test(env), s.r.choice(env), s.expr(env, 1)
                    e = f'if {c[0]} then {a[0]} else {z[0]}', f'{a[1]} if {c[1]} else {z[1]}'
                else:
                    e = s.expr(env, s.pick(1, 1, 2, 3))
                out.append(('let', name, e))
                env.append((name, name))
            else:
                out.append(s.write(env))
        r = s.r.random()
        if deep and r < .45:
            end = 'if', s.test(env), s.body(env, deep - 1), s.body(env, deep - 1)
        else:
            if not out or deep == 2 and all(o[1][0] == 'x' for o in out):
                out.append(s.write(env))
            x = []
            for v in s.sums:
                if s.r.random() < .5:
                    y = s.expr(env, 1)
                    x.append((f'Float.mul(Float.add({v}, {y[0]}), {HALF})', f'mul(add({v}, {y[1]}), {HALF})'))
                else:
                    x.append(s.r.choice(env + [(q, q) for q in s.sums]))
            if s.r.random() < .08:
                z = s.pick('0', 'j', 'i')
                end = s.call('i + 1', (z, z), x)
            else:
                z = s.pick(*[('j + 1', 'j + 1')] * 4, ('j + 2', 'j + 2'), ('4 - (4 - j) / 2', '4 - (4 - j) // 2'))
                end = s.call('i', z, x)
        return 'do', out, end

    def text(s, t, pad='  '):
        if t[0] == 'leave':
            return pad + t[1][0]
        if t[0] == 'again':
            return f'{pad}{s.name}(m, b, {t[1][0]}, {t[2][0]}{"".join(", " + x for x, _ in t[3])}{", w" * s.width})'
        if t[0] == 'if':
            return f'{pad}if {t[1][0]} then (\n{s.text(t[2], pad + "  ")}) else\n{s.text(t[3], pad)}'
        return ''.join(f'{pad}let {n} := {e[0]};\n' for _, n, e in t[1]) + s.text(t[2], pad)

    def steps(s, t, d):
        pad = ' ' * d
        if t[0] == 'leave':
            return f'{pad}{t[1][1]}\n'
        if t[0] == 'again':
            return f'{pad}{", ".join(["i", "j", *s.sums])} = {", ".join([t[1][1], t[2][1], *(y for _, y in t[3])])}\n{pad}continue\n'
        if t[0] == 'if':
            return f'{pad}if {t[1][1]}:\n{s.steps(t[2], d + 1)}{pad}else:\n{s.steps(t[3], d + 1)}'
        return ''.join(f'{pad}{n} = {e[1]}\n' for _, n, e in t[1]) + s.steps(t[2], d)

    def model(s) -> int:
        def table(x):
            v = bytearray()
            for _ in range(SIZE // 8):
                v += struct.pack('<d', x / 64)
                x = (x * 7 + 3) % 101
            return v
        names = dict(MODEL, Skip=Skip)
        exec(s.python, names)
        m = table(5)
        h = names['run'](m, table(17))
        for x in m:
            h = (h ^ x) * 1099511628211 & M
        return h


def program(loops: list[Loop]) -> str:
    out = PRE + '\n' + '\n'.join(q.fire for q in loops)
    for q in loops:
        out += f'''
partial def try_{q.name}() : u64 uses [Io] :=
  let a := byteBuf({SIZE});
  let b := byteBuf({SIZE});
  let x := fill(byteBufMutBytes(a), 0, 5);
  let y := fill(byteBufMutBytes(b), 0, 17);
  if byteBufLen(a) != {SIZE} || byteBufLen(b) != {SIZE} then (let e := byteBufDrop(b); let f := byteBufDrop(a); 1) else
  let r := {q.name}(byteBufMutBytes(a), byteBufBytes(b), 0, 0{q.first});
  let out := byteBufPush64(byteBuf(0), hash(byteBufBytes(a), 0, r));
  let p := print(byteBufBytes(out));
  let d := byteBufDrop(out);
  let e := byteBufDrop(b);
  let f := byteBufDrop(a);
  p
'''
    return out + '\npartial def main() : u64 uses [Io] :=\n' + ''.join(f'  let {q.name}_ := try_{q.name}();\n' for q in loops) + '  0\n'


def run(source: str, firec: Path, arm64: bool, scratch: Path):
    """The output, or a message."""
    cross = arm64 and platform.machine() not in ('aarch64', 'arm64')
    r = subprocess.run([firec, *(['--linux-arm64'] if cross else [])], input=source.encode(), capture_output=True)
    if r.returncode or not r.stdout:
        return 'rejected: ' + r.stderr.decode(errors='replace')[:300]
    (scratch / 'main.o').write_bytes(r.stdout)
    cc = ['aarch64-linux-gnu-gcc', '-static'] if cross else ['cc']
    subprocess.run([*cc, scratch / 'main.o', *RUNTIME, '-lm', '-pthread', '-o', scratch / 'main'], check=True, capture_output=True)
    try:
        r = subprocess.run([*(['qemu-aarch64'] if cross else []), scratch / 'main'], capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        return 'does not end'
    return r.stdout if r.returncode == 0 else f'exit status {r.returncode}'


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--batches', type=int, default=40)
    ap.add_argument('--loops', type=int, default=20)
    ap.add_argument('--arm64', action='store_true')
    ap.add_argument('--firec', type=Path, default=FIREC)
    ap.add_argument('--keep', type=Path)
    args = ap.parse_args()
    wrong = total = skipped = 0
    with tempfile.TemporaryDirectory(prefix='fire-fuzz-float-') as d:
        for batch in range(args.batches):
            r, loops, want = random.Random(f'{args.seed} {batch}'), [], []
            while len(loops) < args.loops:
                q = Loop(r, f'f{len(loops)}')
                try:
                    want.append(q.model())
                    loops.append(q)
                except Skip:
                    skipped += 1
            got = run(program(loops), args.firec, args.arm64, Path(d))
            total += len(loops)
            if got == b''.join(struct.pack('<Q', w) for w in want):
                continue
            for q, w in zip(loops, want):
                got = run(program([q]), args.firec, args.arm64, Path(d))
                if got == struct.pack('<Q', w):
                    continue
                wrong += 1
                what = got if isinstance(got, str) else f'{int.from_bytes(got, "little")}, not {w}'
                print(f'seed {args.seed} batch {batch} loop {q.name}: {what}\n{q.fire}', flush=True)
                if args.keep:
                    args.keep.mkdir(parents=True, exist_ok=True)
                    (args.keep / f'{args.seed}_{batch}_{q.name}.fire').write_text(f'-- expect: {w}\n' + program([q]))
    print(f'float loops{" (ARM64)" if args.arm64 else ""}: {total} run, {wrong} wrong; {skipped} left out for infinities, NaN or length')
    sys.exit(wrong != 0)


if __name__ == '__main__':
    main()
