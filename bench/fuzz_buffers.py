#!/usr/bin/env python3
"""Random loops over several buffers against a Python model, on x86-64, ARM64 (qemu) and Windows x64 (wine).

fuzz_loops.py gives every loop one buffer. Here a loop takes up to five (Bytes, MutBytes and View, in any
place among its parameters), hands them on in the same or another order, and calls further loops over some
of them, which the compiler puts inside. Indexes are a base plus a counter times a stride, mostly without a
test, since the contracts already bound them.

usage: fuzz_buffers.py [--seed N] [--batches N] [--loops N] [--arm64] [--windows] [--firec PATH] [--keep DIR]
"""
import argparse
import copy
import platform
import random
import sys
import tempfile
from pathlib import Path

from fuzz_loops import FIREC, M, OPS, build_and_run, prepare

SIZE = 64
KIND = {'B': 'Bytes', 'M': 'MutBytes', 'V': 'View'}
PRE = '''partial def fill(b: MutBytes, i: u64, s: u64) : u64 :=
  if i >= byteLen(b) then 0 else
  let s2 := Bit.add(Bit.mul(s, 6364136223846793005), 1442695040888963407);
  let w := byteSet(b, i, Bit.shr(s2, 33));
  fill(b, i + 1, s2)
partial def hash(b: Bytes, i: u64, h: u64) : u64 :=
  if i >= byteLen(b) then h else
  hash(b, i + 1, Bit.mul(Bit.xor(h, byteGet(b, i)), 1099511628211))
partial def words(b: Buffer, i: u64) : Buffer
  ensures len(result) = len(b)
:=
  if i >= len(b) then b else words(set(b, i, Bit.mul(Bit.add(i, 77), 6364136223846793005)), i + 1)
'''
WIDE = (0x0101010101010101, 0x8080808080808080, M, 1 << 31)    # constants that do not fit into an instruction
LEN = {'B': [('byteLen({})', 64), ('(byteLen({}) - 8)', 56), ('((byteLen({}) - 8) / 8)', 7), ('(byteLen({}) / 8)', 8)], 'V': [('len({})', 8)]}
CMP = {'<': lambda a, b: a < b, '>': lambda a, b: a > b, '=': lambda a, b: a == b, '!=': lambda a, b: a != b}


def text(e):
    if isinstance(e, (str, int)):
        return str(e)
    k, *a = e
    if k in ('+', '*', '%', '/'):
        return f'({text(a[0])} {k} {text(a[1])})'
    if k == 'get':
        return f'get({a[1]}, {text(a[2])})' if a[0] == 'V' else f'byteGet{a[0]}({a[1]}, {text(a[2])})'
    if k == 'len':
        return a[0]
    if k == 'if':
        return f'(if {text(a[1])} {a[0]} {text(a[2])} then {text(a[3])} else {text(a[4])})'
    return f'Bit.{k}({text(a[0])}, {text(a[1])})'


def value(e, env):
    if not isinstance(e, tuple):
        return env[e] if isinstance(e, str) else e
    k, *a = e
    if k == 'get':
        i, w = value(a[2], env), {'V': 8, '64': 8, '32': 4, '': 1}[a[0]]
        i *= 8 if a[0] == 'V' else 1
        assert i + w <= SIZE, text(e)
        return int.from_bytes(env[a[1]][i:i + w], 'little')
    if k == 'len':
        return a[1]
    if k == 'if':
        return value(a[3] if CMP[a[0]](value(a[1], env), value(a[2], env)) else a[4], env)
    x, y = value(a[0], env), value(a[1], env)
    r = x + y if k == '+' else x * y if k == '*' else x % y if k == '%' else x // y if k == '/' else OPS[k](x, y)
    assert r <= M, text(e)
    return r


class Loop:
    """One self-calling function. `have` are the buffers that its caller can pass, `depth` how many loops may go inside."""

    def __init__(s, r, name, have, depth):
        s.name, s.inner = name, []
        s.passed = r.sample(have, r.randint(1, len(have))) if r.random() < .5 else r.sample(have, len(have))
        while len(s.passed) < 5 and (again := [b for b in s.passed if b[1] != 'M']) and r.random() < .2:
            s.passed.append(r.choice(again))        # the same read-only buffer twice
        s.bufs = [(f'b{q}', kind) for q, (_, kind) in enumerate(s.passed)]
        s.top = r.choice([1, 2, 3, 4, 7])           # the last value of the counter
        s.down = r.random() < .3
        s.busy = r.random() < .5                    # expressions with several accesses, and more fixed offsets
        s.bases = [(f'o{q}', r.choice([4, 8, 16, 24, 32])) for q in range(r.choice([0, 1, 1, 2]))]     # with the largest value
        s.words = [f'x{q}' for q in range(r.choice([0, 1, 1, 2, 3, 7]))]
        s.words = s.words[:7 - len(s.bufs + s.bases)]                   # at most eight parameters
        s.order = [n for n, _ in s.bufs + s.bases] + s.words + ['i']
        r.shuffle(s.order)
        env, s.body = s.words + ['i'] + [n for n, _ in s.bases], []
        inside = r.sample(range(1, 5), min(depth, r.choice([0, 1, 1, 2])))
        for q in range(r.randint(1, 5)):
            x, v = r.random(), f'v{q}'
            if q in inside:
                l = Loop(r, f'{name}_{q}', s.bufs, depth - 1)
                s.inner.append(l)
                s.body.append(('call', v, l, l.first(r, s, env)))
            elif x < .45:
                s.body.append(('let', v, s.load(r, env)))
            elif x < .75 and any(k == 'M' for _, k in s.bufs):
                b, w = r.choice([n for n, k in s.bufs if k == 'M']), r.choice(['64', '64', '32', ''])
                at = s.index(r, w)
                new = r.choice([s.expr(r, env), ('add', ('get', w, b, at), s.load(r, env)), ('xor', ('get', w, b, at), ('mul', r.choice(env), s.load(r, env)))])
                s.body.append(('set', w, b, at, new))
                continue
            elif x < .82:
                s.body.append(s.leave(r, env))
                continue
            else:
                s.body.append(('let', v, s.expr(r, env)))
            env = env + [v, v]
        if r.random() < .3:
            s.body.append(s.leave(r, env))
        s.end = s.expr(r, s.words + ['i'] + [n for n, _ in s.bases]) if r.random() < .7 else 0
        long = [n for n, k in s.bufs if k != 'V']
        s.guard = (r.choice(long), r.choice(s.words + ['i'])) if long and r.random() < .3 else None    # never taken, but a length is read first
        s.next = {'i': ('sub', 'i', 1) if s.down else ('+', 'i', 1)}
        for n, top in s.bases:
            s.next[n] = n if r.random() < .8 else s.base(r, top, s, env)
        for n in s.words:
            s.next[n] = n if r.random() < .3 else s.expr(r, env)
        for kind in KIND:                           # hand the buffers on, sometimes in another order
            same = [n for n, k in s.bufs if k == kind]
            s.next |= zip(same, r.sample(same, len(same)) if r.random() < .15 else same)

    def index(s, r, w):
        """An offset of a value of width w, bounded by the contract of this loop."""
        size = {'64': 8, '32': 4, '': 1}[w]
        room, e = SIZE - size, None
        if s.busy and r.random() < .5:
            b, top = r.choice(s.bases + [('i', s.top), (0, 0)])
            if top <= room:
                return ('+', b, r.randint(0, room - top)) if b else r.randrange(0, room + 1, size)
        if s.bases and r.random() < .7:
            b, top = r.choice(s.bases)
            if top <= room:
                e, room = b, room - top
        if r.random() < .85:
            steps = [k for k in (1, 2, 4, 8, 16, size, size) if k * s.top <= room]
            if steps:
                k = r.choice(steps)
                j = 'i' if k == 1 else ('*', 'i', k)
                e, room = j if e is None else ('+', *r.sample([e, j], 2)), room - k * s.top
        if e is None:
            return r.choice([0, room, ('%', r.choice(s.words + ['i']), room + 1)])
        return ('+', e, r.randint(1, min(room, 16))) if room and r.random() < .3 else e

    def load(s, r, env):
        b, kind = r.choice(s.bufs)
        if kind == 'V':
            at = r.choice((['i'] if s.top < 8 else []) + [('/', s.index(r, '64'), 8), ('and', r.choice(env), 7), ('%', r.choice(env), 8)])
            return ('get', 'V', b, at)
        w = r.choice(['64', '64', '32', ''])
        return ('get', w, b, s.index(r, w))

    def leave(s, r, env):
        """A way out: a small number or the length of a buffer against some value."""
        b, kind = r.choice(s.bufs)
        t, n = r.choice(LEN.get(kind, LEN['B']))
        x, y = (('and', r.choice(env), 7), r.randrange(8)) if r.random() < .6 else (r.choice([r.choice(env), ('and', r.choice(env), 63)]), ('len', t.format(b), n))
        return 'leave', r.choice(list(CMP)), x, y, s.expr(r, env)

    def expr(s, r, env, deep=2):
        x, left, right = r.random(), .4 + .4 * s.busy, .3 + .4 * s.busy
        if x < .3 + .1 * s.busy:
            return s.load(r, env)
        if x < .4 + .05 * s.busy:
            return ('if', r.choice(list(CMP)), r.choice(env), r.choice(env + [3]), r.choice(env), s.expr(r, env, 0))
        if x < .47:
            return (r.choice('%/'), r.choice(env), r.choice([3, 5, 7, 8, 10, 100, 641, 1 << 32]))
        o = r.choice(['add', 'add', 'xor', 'mul', 'sub', 'sub', 'and', 'or', 'shr', 'shl'])
        a = s.expr(r, env, deep - 1) if deep and r.random() < left else r.choice(env)
        if o in ('shr', 'shl'):
            return (o, a, r.choice([1, 5, 13, ('and', r.choice(env), 63)]))
        return (o, a, s.expr(r, env, deep - 1) if deep and r.random() < right else r.choice(env + [3, 8, 31, *WIDE]))

    @staticmethod
    def base(r, top, outer, env):
        """A value up to `top` that the caller, `outer`, can prove."""
        k = [k for k in (1, 2, 4, 8, 16) if outer and k * outer.top <= top]
        old = [n for n, t in outer.bases if t <= top] if outer else []
        return r.choice([0, top, ('%', r.choice(env), top + 1)] + [('*', 'i', r.choice(k or [1]))] * 3 * bool(k) + old)

    def first(s, r, outer, env):
        a = {n: p for (n, _), (p, _) in zip(s.bufs, s.passed)} | {'i': s.top if s.down else 0}
        a |= {n: s.base(r, top, outer, env) for n, top in s.bases}
        return a | {n: r.choice(env + [1]) if r.random() < .6 or not outer else outer.expr(r, env, 1) for n in s.words}

    def call(s, args):
        return f'{s.name}({", ".join(text(args[n]) for n in s.order)})'

    def source(s):
        kinds = {n: KIND[k] for n, k in s.bufs}
        out = ''.join(l.source() for l in s.inner if any(b[0] == 'call' and b[2] is l for b in s.body))
        out += f'partial def {s.name}({", ".join(f"{n}: {kinds.get(n, "u64")}" for n in s.order)}) : u64\n'
        needs = [f'len({n}) = {SIZE // 8}' if k == 'V' else f'byteLen({n}) = {SIZE}' for n, k in s.bufs]
        out += f'  requires {" && ".join(needs + [f"i <= {s.top}"] + [f"{n} <= {t}" for n, t in s.bases])}\n'
        end = text(s.end)
        out += f':= if byteLen({s.guard[0]}) < 8 then {s.guard[1]} else\n   ' if s.guard else ':= '
        out += f'if i = {0 if s.down else s.top} then {end} else\n'
        for q, b in enumerate(s.body):
            if b[0] == 'let':
                out += f'  let {b[1]} := {text(b[2])};\n'
            elif b[0] == 'call':
                out += f'  let {b[1]} := {b[2].call(b[3])};\n'
            elif b[0] == 'set':
                out += f'  let u{q} := byteSet{b[1]}({b[2]}, {text(b[3])}, {text(b[4])});\n'
            else:
                out += f'  if {text(b[2])} {b[1]} {text(b[3])} then {text(b[4])} else\n'
        return out + f'  {s.name}({", ".join(("i - 1" if s.down else "i + 1") if n == "i" else text(s.next[n]) for n in s.order)})\n'

    def run(s, env):
        while env['i'] != (0 if s.down else s.top):
            env = dict(env)
            for b in s.body:
                if b[0] == 'let':
                    env[b[1]] = value(b[2], env)
                elif b[0] == 'call':
                    env[b[1]] = b[2].run({n: value(x, env) for n, x in b[3].items()})
                elif b[0] == 'set':
                    w, i, v = int(b[1] or 8) // 8, value(b[3], env), value(b[4], env)
                    assert i + w <= SIZE
                    env[b[2]][i:i + w] = (v & (1 << 8 * w) - 1).to_bytes(w, 'little')
                elif CMP[b[1]](value(b[2], env), value(b[3], env)):
                    return value(b[4], env)
            env = {n: value(x, env) for n, x in s.next.items()}
        return value(s.end, env)


class Case:
    def __init__(s, r, n):
        s.n = n
        s.kinds = r.choice(['B', 'M', 'MB', 'BB', 'MBB', 'MBB', 'MMB', 'BBB', 'MBBB', 'MMBB', 'BV', 'MVV', 'MBV', 'MMBBV', 'MMMM', 'BBBBB'])
        s.have = [(f'a{q}', k) for q, k in enumerate(s.kinds)]
        s.loop = Loop(r, f'L{n}', s.have, 2)
        s.args = s.loop.first(r, None, [1, 5, 1 << 40, M])

    def source(s):
        out, names = s.loop.source() + f'partial def W{s.n}() : u64 :=\n', {}
        for q, k in enumerate(s.kinds):
            if k == 'V':
                out += f'  let c{q} := words(buffer(8), 0);\n'
                names[f'a{q}'] = f'borrow(c{q})'
            else:
                out += f'  let c{q} := byteBuf({SIZE}); let f{q} := fill(byteBufMutBytes(c{q}), 0, {77 + q});\n'
                names[f'a{q}'] = f'byteBuf{KIND[k]}(c{q})'
        out += f'  let h0 := {s.loop.call({n: names.get(x, x) if isinstance(x, str) else x for n, x in s.args.items()})};\n'
        kept = [q for q, k in enumerate(s.kinds) if k != 'V']
        for n, q in enumerate(kept):
            out += f'  let h{n + 1} := hash(byteBufBytes(c{q}), 0, h{n});\n'
        return out + f'  h{len(kept)}\n'

    def model(s):
        bufs = {}
        for q, k in enumerate(s.kinds):
            x, m = 77 + q, bytearray()
            for i in range(SIZE if k != 'V' else 0):
                x = x * 6364136223846793005 + 1442695040888963407 & M
                m.append(x >> 33 & 255)
            for i in range(8 if k == 'V' else 0):
                m += ((i + 77) * 6364136223846793005 & M).to_bytes(8, 'little')
            bufs[f'a{q}'] = m
        h = s.loop.run({n: value(x, bufs) for n, x in s.args.items()})
        for q, k in enumerate(s.kinds):
            for b in bufs[f'a{q}'] if k != 'V' else b'':
                h = (h ^ b) * 1099511628211 & M
        return h


def program(cases):
    return PRE + ''.join(c.source() for c in cases) + ''.join(f'#eval W{c.n}()\n' for c in cases), [str(c.model()) for c in cases]


def without(x, name):
    if x == name:
        return 1
    return tuple(without(y, name) for y in x) if isinstance(x, tuple) else {k: without(y, name) for k, y in x.items()} if isinstance(x, dict) else x


def loops(l):
    yield l
    for i in l.inner:
        yield from loops(i)


def smaller(case):
    for q, l in enumerate(loops(case.loop)):
        def variant(change):
            c = copy.deepcopy(case)
            change(list(loops(c.loop))[q])
            return c
        for k in range(len(l.body)):
            def drop(x):
                b = x.body.pop(k)
                if b[0] in ('let', 'call'):
                    x.body[k:] = [without(y, b[1]) for y in x.body[k:]]
                    x.next = without(x.next, b[1])
            yield variant(drop)
            for part in (y for y in l.body[k][-1][1:] if l.body[k][0] in ('let', 'set')) if isinstance(l.body[k][-1], tuple) else ():
                if isinstance(part, tuple) or part in l.words:
                    yield variant(lambda x: x.body.__setitem__(k, (*x.body[k][:-1], part)))
        if l.end != 0:
            yield variant(lambda x: setattr(x, 'end', 0))
        for n in l.next:
            if n not in ('i', l.next[n]):
                yield variant(lambda x: x.next.__setitem__(n, n))


def shrink(case, wrong):
    again = True
    while again:
        again = False
        for c in smaller(case):
            if len(c.source()) < len(case.source()) and wrong(c):
                case, again = c, True
                break
    return case


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--batches', type=int, default=8)
    ap.add_argument('--loops', type=int, default=40)
    ap.add_argument('--arm64', action='store_true', help='also run the Linux ARM64 code under qemu-aarch64')
    ap.add_argument('--windows', action='store_true', help='also run the Windows x64 code under wine (needs mingw-w64)')
    ap.add_argument('--firec', type=Path, default=FIREC, help='compiler to test')
    ap.add_argument('--first', action='store_true', help='stop at the first batch that is wrong, for a compiler broken on purpose')
    ap.add_argument('--keep', type=Path, help='write each failing program here, cut down')
    a = ap.parse_args()
    r, done, bad, rejected = random.Random(a.seed), 0, 0, 0
    targets = [platform.machine()] + ['arm64'] * a.arm64 + ['windows'] * a.windows
    with tempfile.TemporaryDirectory(prefix='fire-buffers-') as d:
        tmp = Path(d)
        for target in targets:
            prepare(target, tmp)
        for batch in range(a.batches):
            cases = [Case(r, k) for k in range(a.loops)]
            for target in targets:
                def run(some):
                    src, want = program(some)
                    return build_and_run(a.firec, src, target, tmp), want
                got, want = run(cases)
                if got == want:
                    done += len(cases)
                    continue
                if a.first and not (isinstance(got, str) and got.startswith('rejected')):
                    print(f'seed {a.seed}: batch {batch + 1} is wrong')
                    sys.exit(1)
                for c in cases:
                    got, want = run([c])
                    done += 1
                    if isinstance(got, str) and got.startswith('rejected'):
                        rejected += 1
                        if 'prove' not in got and 'inconclusive' not in got:
                            print(got, program([c])[0], sep='\n')
                    elif got != want:
                        bad += 1
                        name = f'{target}_{a.seed}_{batch}_{c.n}'
                        print(f'{name}: got {got}, want {want}')
                        if a.keep:
                            def wrong(x):
                                got, want = run([x])
                                return got != want and not (isinstance(got, str) and got.startswith('rejected'))
                            src, want = program([shrink(c, wrong)])
                            a.keep.mkdir(parents=True, exist_ok=True)
                            (a.keep / f'{name}.fire').write_text(f'-- expect: {" ".join(want)}\n{src}')
    print(f'seed {a.seed}: {done} loops over several buffers, {bad} wrong, {rejected} rejected by the checker')
    sys.exit(bool(bad))


if __name__ == '__main__':
    main()
