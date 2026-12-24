#!/usr/bin/env python3
"""Random loops that use up to 32 names of their function, and functions with up to 32 parameters that call
themselves, against a Python model, on x86-64, ARM64 (under qemu) and Windows x64 (under wine).

Each name is a parameter of the function that the loop becomes: beyond the registers it is on the stack, and more than
sixteen are handed to the next round over the stack. The names are numbers, flags, texts and lists.

usage: fuzz_names.py [--seed N] [--batches N] [--arm64] [--windows] [--firec PATH]
"""
import argparse
import platform
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from fuzz_loops import FIREC, build_and_run, prepare  # noqa: E402

M = (1 << 64) - 1
OPS = {'+%': lambda a, b: (a + b) & M, '-%': lambda a, b: (a - b) & M, '*%': lambda a, b: (a * b) & M, '^': lambda a, b: a ^ b,
       '&': lambda a, b: a & b, '|': lambda a, b: a | b}
PRE = '''def at(s: Bytes, i: u64): u64 := if i < len(s) then s[i] else 0
def item(xs: Bytes, i: u64): u64 := if i < len(xs) / 8 then byteGet64(xs, i * 8) else 0
def setItem(xs: ByteBuf, i: u64, x: u64): ByteBuf := if i < len(xs) / 8 then byteBufSet64(xs, i, x) else xs
def sum(xs: Bytes): u64 := { let t := 0; for i in 0..len(xs) / 8 { t := t *% 31 +% item(xs, i); } t }
'''


def rnd(r):
    return r.choice([0, 1, 2, 5, r.randrange(1000), M, r.getrandbits(64)])


class Program:
    """names[x] is (type, value at the start). A step is (target, kind, a, op, b, condition)."""

    def __init__(self, r, k):
        self.k, n = k, r.randint(4, 30)
        kinds = ['u'] * 8 + ['b', 'b', 't', 'l']
        self.names = {}
        for i in range(n):
            t = r.choice(kinds)
            v = {'u': lambda: rnd(r), 'b': lambda: r.random() < .5, 't': lambda: bytes(r.choice(b'abcxyz') for _ in range(r.randint(0, 9))),
                 'l': lambda: [rnd(r) for _ in range(r.randint(0, 4))]}[t]()
            self.names[f'{t}{i}'] = (t, v)
        us = [x for x, (t, _) in self.names.items() if t == 'u'] or ['i']
        self.us, self.r = us, r
        self.steps = [self.step(x) for x in r.sample(list(self.names), r.randint(1, n)) if self.names[x][0] != 't']
        for x, (t, _) in self.names.items():        # a name that no step reads would not be a parameter of the loop
            y = r.choice([u for u in us if u != 'i'] or [None])
            if y and r.random() < .8:
                read = {'u': x, 'b': f'(if {x} then 1 else 2)', 't': f'at({x}, i)', 'l': f'item({x}, i)'}[t]
                self.steps.append((y, 'set', y, r.choice(['+%', '^']), read, self.cond()))
        r.shuffle(self.steps)
        self.leave = [(r.choice(us), r.randint(5, 13), w) for w in ('break', 'return') if r.random() < .3]
        self.rounds = [0, 1, 3, r.randint(4, 12)]
        self.first = r.sample([x for x in self.names if self.names[x][0] == 'u'], min(len([x for x in us if x != 'i']), r.randint(0, 12)))

    def cond(self):
        r = self.r
        bs = [x for x, (t, _) in self.names.items() if t == 'b']
        return r.choice([None, None, f'i % {r.randint(2, 4)} = 1', f'{r.choice(self.us)} < {r.choice(self.us)}'] + ([r.choice(bs)] if bs else []))

    def step(self, x):
        r, t = self.r, self.names[x][0]
        a, b, o = r.choice(self.us), r.choice(self.us), r.choice(list(OPS))
        return (x, {'u': 'set', 'b': 'flag', 'l': r.choice(['push', 'put'])}[t], a, r.choice(['<', '=', '>=']) if t == 'b' else o, b, self.cond())

    def fire(self):
        lit = {'u': str, 'b': lambda v: str(v).lower(), 't': lambda v: f'"{v.decode()}"'}
        out = [f'def f{self.k}({", ".join(["n: u64"] + [f"{x}_: u64" for x in self.first])}): u64 := {{']
        for x, (t, v) in self.names.items():
            out.append(f'  let {x} := ' + (f'{x}_' if x in self.first else lit[t](v) if t != 'l' else 'byteBuf(0)') + ';')
            if t == 'l':
                out += [f'  push64({x}, {y});' for y in v]
        out.append('  for i in 0..n {')
        for x, kind, a, o, b, c in self.steps:
            s = {'set': f'{x} := {a} {o} {b};', 'flag': f'{x} := {a} {o} {b};', 'push': f'push64({x}, {a} {o} {b});',
                 'put': f'setItem({x}, i, {a} {o} {b});'}[kind]
            out.append(f'    if {c} {{ {s} }}' if c else f'    {s}')
        for x, d, w in self.leave:
            out.append(f'    if {x} % {d} = 3 {{ {"break" if w == "break" else f"return {x} ^ i"}; }}')
        parts = [{'u': x, 'b': f'(if {x} then 5 else 7)', 't': f'at({x}, 0)', 'l': f'sum({x})'}[t] for x, (t, _) in self.names.items()]
        out.append('  }\n  let t := 0;')
        out += [f'  t := t *% 7 +% {p};' for p in parts]
        out.append('  t\n}')
        args = [str(self.names[x][1]) for x in self.first]
        return '\n'.join(out) + '\n' + ''.join(f'#eval f{self.k}({", ".join([str(n), *args])})\n' for n in self.rounds)

    def model(self, n):
        v = {x: list(y) if t == 'l' else y for x, (t, y) in self.names.items()}

        def val(e):
            if e.startswith('(if '):
                return 1 if v[e.split()[1]] else 2
            if e.startswith('at('):
                s = v[e[3:-4]]
                return s[v['i']] if v['i'] < len(s) else 0
            if e.startswith('item('):
                s = v[e[5:-4]]
                return s[v['i']] if v['i'] < len(s) else 0
            return v[e]

        def holds(c):
            if c is None:
                return True
            w = c.split()
            return v[c] if len(w) == 1 else v['i'] % int(w[2]) == 1 if w[1] == '%' else v[w[0]] < v[w[2]]
        for i in range(n):
            v['i'] = i
            for x, kind, a, o, b, c in self.steps:
                if not holds(c):
                    continue
                p, q = val(a), val(b)
                if kind == 'flag':
                    v[x] = {'<': p < q, '=': p == q, '>=': p >= q}[o]
                elif kind == 'set':
                    v[x] = OPS[o](p, q)
                elif kind == 'push':
                    v[x].append(OPS[o](p, q))
                elif i < len(v[x]):
                    v[x][i] = OPS[o](p, q)
            stop = False
            for x, d, w in self.leave:
                if v[x] % d == 3:
                    if w == 'return':
                        return v[x] ^ i
                    stop = True
                    break
            if stop:
                break
        t = 0
        for x, (k, _) in self.names.items():
            y = v[x]
            if k == 'l':
                s = 0
                for z in y:
                    s = (s * 31 + z) & M
                y = s
            t = (t * 7 + (y if k in 'ul' else (5 if y else 7) if k == 'b' else (y[0] if y else 0))) & M
        return t


class Calls:
    """A function with many parameters that calls itself, at the end or within a sum."""

    def __init__(self, r, k):
        self.k, self.n = k, r.randint(9, 32)
        self.next = [(r.randrange(1, self.n), r.choice(['+%', '-%', '*%', '^']), r.randrange(1, self.n)) for _ in range(1, self.n)]
        self.deep, self.args = r.random() < .5, [rnd(r) for _ in range(1, self.n)]
        self.rounds = [0, 1, 2, r.randint(3, 20)]

    def fire(self):
        p = [f'p{i}' for i in range(self.n)]
        call = f'g{self.k}(p0 - 1, ' + ', '.join(f'p{a} {o} p{b}' for a, o, b in self.next) + ')'
        end = '0'
        for x in p[1:]:
            end = f'({end} *% 5 +% {x})' if x != p[-1] else f'{end} *% 5 +% {x}'
        return (f'def g{self.k}({", ".join(x + ": u64" for x in p)}): u64 :=\n  if p0 = 0 then {end}\n  else {call}{" +% p1" if self.deep else ""}\n'
                + ''.join(f'#eval g{self.k}({", ".join(map(str, [n, *self.args]))})\n' for n in self.rounds))

    def model(self, n):
        v, extra = [0, *self.args], 0
        for _ in range(n):
            extra += v[1] if self.deep else 0
            v = [0] + [OPS[o](v[a], v[b]) for a, o, b in self.next]
        t = 0
        for x in v[1:]:
            t = (t * 5 + x) & M
        return (t + extra) & M


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--batches', type=int, default=6)
    ap.add_argument('--arm64', action='store_true', help='also run the Linux ARM64 code under qemu-aarch64')
    ap.add_argument('--windows', action='store_true', help='also run the Windows x64 code under wine (needs mingw-w64)')
    ap.add_argument('--firec', type=Path, default=FIREC, help='compiler to test')
    a = ap.parse_args()
    targets = [platform.machine()] + ['arm64'] * a.arm64 + ['windows'] * a.windows
    r, done, bad, wide = random.Random(a.seed), 0, 0, 0
    with tempfile.TemporaryDirectory(prefix='fire-names-') as d:
        tmp = Path(d)
        for t in targets:
            prepare(t, tmp)
        for b in range(a.batches):
            ps = [(Program if k % 4 else Calls)(r, k) for k in range(12)]
            for t in targets:
                for group in (ps, *([p] for p in ps)):      # one by one only if the batch differs
                    want = [str(p.model(n)) for p in group for n in p.rounds]
                    got = build_and_run(a.firec, PRE + ''.join(p.fire() for p in group), t, tmp)
                    if got == want:
                        done += len(group)
                        if group is ps:
                            break
                    elif group is not ps:
                        done += 1
                        if 'more than 32 variables' in got or 'bytes of stack' in got:
                            wide += 1
                            continue
                        bad += 1
                        print(f'seed {a.seed} batch {b} {t}: got {str(got)[:300]}, want {want}\n{group[0].fire()}')
    print(f'{"FAIL" if bad else "OK"}: {done} programs with many names, {bad} wrong, {wide} too large')
    sys.exit(bool(bad))


if __name__ == '__main__':
    main()
