#!/usr/bin/env python3
"""The blocks in examples/cookbook give the same results as Python, alone and together.

Each example program runs fixed cases and random commands, which a model in Python answers too. Lines end
with \\n or \\r\\n, blank and unknown lines stand between them, and the last newline may be missing. Then
all six reusable parts are compiled in one program, as are all six examples, and the program in
examples/cookbook/README.md is put together with the commands given there.

usage: check_cookbook.py [--arm64] [--seed N]
"""
import argparse
import bisect
import heapq
import os
import platform
import random
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
RUNTIME = [ROOT / 'runtime' / f'{n}.c' for n in ('os', 'heap', 'float')]
COOKBOOK = ROOT / 'examples/cookbook'
NATIVE_ARM = platform.machine() in ('arm64', 'aarch64')
MARK = '-- Example and test\n'
LIBRARY = '\n#std\n' + (ROOT / 'std/std.fire').read_text()

W = 2**64
EDGE = [0, 1, 2, 7, 8, 9, 10, 255, 256, 2**32 - 1, 2**32, 2**32 + 1, 2**63 - 1, 2**63, W - 8, W - 2, W - 1]


# The models. Each takes the commands as (letter, numbers) and returns the lines of the output.

def words_model(commands):
    v, out = [], []
    for c, (x, y, *_) in commands:
        if c == 'm':
            v = [y] * x if x <= 2**41 else []
        elif c == 'u':
            v.append(x)
        elif c == 'o':
            del v[-1:]
        elif c == 's' and x < len(v):
            v[x] = y
        elif c == 'g':
            out.append(f'{v[x] if x < len(v) else y}')
        elif c == 't':
            out.append(f'{v[-1] if v else x}')
        elif c == 'b':
            out.append(f'{bisect.bisect_left(v, x)}')
        elif c == 'l':
            out.append(f'{len(v)}')
    return out


def sort_model(commands):
    out = []
    for c, numbers in commands:
        if c == 'w':
            v = sorted(numbers)
        elif c == 'p':  # sorted() is stable; a last key without a value stays at the end
            pairs = sorted(zip(numbers[::2], numbers[1::2]), key=lambda p: p[0])
            v = [x for p in pairs for x in p] + numbers[len(numbers) & ~1:]
        else:
            continue
        if v:
            out.append(' '.join(map(str, v)))
    return out


def map_model(commands):
    keys, values, where, out = [], [], {}, []
    for c, (x, y, *_) in commands:
        if c == 's' or c == 'a':
            if x not in where:
                where[x] = len(keys)
                keys.append(x)
                values.append(0)
            i = where[x]
            values[i] = y if c == 's' else (values[i] + y) % W
        elif c == 'r' and x in where:  # the last entry moves into the gap
            i, k, v = where.pop(x), keys.pop(), values.pop()
            if k != x:
                keys[i], values[i], where[k] = k, v, i
        elif c == 'c':
            keys, values, where = [], [], {}
        elif c == 'g':
            out.append(f'{values[where[x]] if x in where else y}')
        elif c == 'h':
            out.append(f'{int(x in where)}')
        elif c == 'n':
            out.append(f'{len(keys)}')
        elif c == 'e':
            out.append(f'{keys[x]} {values[x]}' if x < len(keys) else '0 0')
        elif c == 'v':
            out += [f'{k} {v}' for k, v in zip(keys, values)]
    return out


def queue_model(commands):
    heap, out = [], []
    for c, (x, y, *_) in commands:
        if c == 'p':
            heapq.heappush(heap, (x, y))
        elif c == 'r' and heap:
            heapq.heappop(heap)
        elif c == 'c':
            heap = []
        elif c == 't':
            out.append('%d %d' % (heap[0] if heap else (0, 0)))
        elif c == 'n':
            out.append(f'{len(heap)}')
    return out


def ordered_model(commands):
    keys, values, out, most = [], {}, [], 0
    for c, (x, y, *_) in commands:
        if c == 's':
            if x not in values:
                bisect.insort(keys, x)
            values[x] = y
            most = max(most, len(keys))
        elif c == 'r' and x in values:
            del values[x], keys[bisect.bisect_left(keys, x)]
        elif c == 'g':
            out.append(f'{values.get(x, y)}')
        elif c == 'n':
            out.append(f'{len(keys)}')
        elif c == 'm':  # places of removed keys are used again
            out.append(f'{48 + 32 * most if most else 0}')
        elif c == 'a' or c == 'b':
            i = bisect.bisect_left(keys, x) if c == 'a' else bisect.bisect_right(keys, x) - 1
            out.append(f'{keys[i]} {values[keys[i]]}' if 0 <= i < len(keys) else '0')
        elif c == 'v' or c == 'w':
            out += [f'{k} {values[k]}' for k in (keys if c == 'v' else reversed(keys))]
    return out


def wide_model(commands):
    out = []
    for c, (a, b, d, e, *_) in commands:
        x, y = a * W + b, d * W + e
        z = {'m': a * b, 'a': (x + y) % W**2, 's': (x - y) % W**2, 'd': x // d if d else 0}.get(c)
        if c == 'd':
            out.append(f'{z // W} {z % W} {x % d if d else 0}')
        elif z is not None:
            out.append(f'{z // W} {z % W}')
        elif c == 'l':
            out.append(f'{int(x < y)}')
        elif c == 'x' or c == 'p':
            out.append(f'{(a * b % d if c == "x" else pow(a, b, d)) if d else 0}')
        elif c == 'w':
            out.append(f'{x}')
    return out


# The cases: (name, commands). A command is a letter and its numbers.

def words_cases(r):
    def value():
        return r.choice([r.choice(EDGE), r.randrange(20), r.getrandbits(64)])

    yield 'empty array', [(c, a, 5) for c in 'ogstlb' for a in EDGE]
    for n in range(12):
        yield f'length {n}', [('m', n, 6)] + [(c, a, 9) for a in range(14) for c in 'gsb'] + [('o',), ('t', 1), ('l',)] * 13
    for i in range(60):
        size, grow, commands = 0, r.choice([1, 3, 8]), []  # the size is known, so indexes near the end are common
        for _ in range(r.randrange(1, 1500)):
            c = r.choices('uogstlm', [grow, 3, 4, 4, 2, 1, .02])[0]
            a = value()
            if c in 'gs' and r.random() < .8:
                a = max(0, size + r.randrange(-size - 1, 3))
            if c == 'm':
                a = r.choice([0, 0, 1, 2, r.randrange(3000), 2**41 + 1, 2**61, W - 1])
                size = a if a <= 2**41 else 0
            size = size + 1 if c == 'u' else max(0, size - 1) if c == 'o' else size
            commands.append((c, a, value()))
        yield f'mixed {i}', commands
    for n in [0, 1, 2, 3, 1023, 1024, 1025] + [r.randrange(700) for _ in range(40)]:
        v = sorted(r.randrange(r.choice([1, 2, 30, 10**6, W])) for _ in range(n))
        near = [x for y in r.sample(v, min(n, 100)) for x in (y - 1, y, y + 1) if 0 <= x < W]
        yield f'lower bound, length {n}', [('u', x) for x in v] + [('b', x) for x in near + EDGE]
    n = 60000
    yield 'grow and shrink', [*(('u', x * x) for x in range(n)), *(('g', x) for x in range(0, n, 7)), *[('o',)] * (n + 1),
                              ('t', 3), ('u', 4), ('t', 3)]
    yield 'large', [('m', 1000000, W - 1), ('g', 999999, 1), ('g', 1000000, 1), ('s', 999999, 3), ('t',), ('u', 5), ('b', W - 1), ('l',)]


SHAPES = {
    'random': lambda r, n: [r.getrandbits(64) for _ in range(n)],
    'one width': lambda r, n: (lambda b: [r.getrandbits(b) for _ in range(n)])(r.randrange(1, 65)),
    'many widths': lambda r, n: [r.getrandbits(r.randrange(1, 65)) for _ in range(n)],
    'one bit': lambda r, n: [1 << r.randrange(64) for _ in range(n)],
    'few values': lambda r, n: (lambda s: [r.choice(s) for _ in range(n)])([r.getrandbits(64) for _ in range(5)]),
    'edge values': lambda r, n: [r.choice(EDGE) for _ in range(n)],
    'ascending': lambda r, n: sorted(r.getrandbits(64) for _ in range(n)),
    'descending': lambda r, n: sorted((r.getrandbits(40) for _ in range(n)), reverse=True),
    'nearly sorted': lambda r, n: [r.getrandbits(20) if r.random() < .02 else i for i in range(n)],
    'last one small': lambda r, n: [i + 5 for i in range(n - 1)] + [3] * (n > 0),
    'clusters': lambda r, n: (lambda s: [r.choice(s) + r.randrange(300) for _ in range(n)])([r.getrandbits(63) for _ in range(20)]),
    'one leaves at each byte': lambda r, n: [i // 64 << 56 | (1 << 49 - 8 * (i % 64) if i % 64 < 6 else r.getrandbits(2)) for i in range(n)],
    'sawtooth': lambda r, n: [i % 37 for i in range(n)],
    'all equal': lambda r, n: [r.getrandbits(64)] * n,
}


def sort_cases(r):
    yield 'short', [(c, *(r.randrange(4) for _ in range(n))) for c in 'wp' for n in range(130) for _ in range(6)]
    for name, make in SHAPES.items():
        commands = []
        for top, times in ((12, 40), (60, 40), (120, 40), (700, 20), (5000, 4), (50000, 1)):
            for _ in range(times):
                keys = make(r, r.randrange(top // 2, top))
                extra = [r.getrandbits(64)] if r.random() < .3 else []
                commands += [('w', *keys), ('p', *(x for i, k in enumerate(keys) for x in (k, i)), *extra)]
        yield name, commands


BACK = pow(0x9e3779b97f4a7c15, -1, W)


def unhash(h):
    """A key for map.fire whose upper 32 hash bits, the ones that mapHash returns, are those of h."""
    x = h * BACK % W
    return (x ^ x >> 32) * BACK % W


MAP_KEYS = {
    'tiny': lambda r: r.randrange(6),
    'edge': lambda r: r.choice(EDGE),
    'small': lambda r: r.randrange(300),
    'medium': lambda r: r.randrange(5000),
    'any': lambda r: r.randrange(W),
    'high': lambda r: r.randrange(3000) << 48,
    'grid': lambda r: r.randrange(60) << 32 | r.randrange(60),
    'one hash': lambda r: unhash(5 << 32 | r.randrange(40)),
    'hashes at the end of the index': lambda r: unhash((r.randrange(-9, 9) % 2**32) << 32 | r.randrange(5)),
    'steps': lambda r: r.randrange(3000) * 4096,
}


def map_cases(r):
    for i in range(3):
        for name, key in MAP_KEYS.items():
            weights = r.choice([(40, 10, 10, 25, 10, 4, 4, .1, .02), (20, 5, 35, 25, 10, 4, 4, .1, .02),
                                (5, 40, 5, 40, 5, 5, 5, .1, 0), (60, 20, 5, 10, 5, 0, 1, .02, 0)])
            commands, seen = [('n',)], [0]
            for _ in range(r.choice([30, 300, 3000, 15000])):
                c = r.choices('sarghnevc', weights)[0]
                a = r.choice(seen) if c in 'rgh' and r.random() < .5 else key(r)
                a = r.randrange(len(seen) + 2) if c == 'e' and r.random() < .8 else a
                if c in 'sa' and len(seen) < 3000:
                    seen.append(a)
                commands.append((c, a, r.choice(EDGE) if r.random() < .2 else r.randrange(W)))
            yield f'{name} {i}', commands + [('v',)]
    for order in ('first', 'last', 'random'):  # fill, remove everything and fill again: every size is passed twice
        commands = []
        for _ in range(2):
            keys = list(dict.fromkeys(key(r) for key in MAP_KEYS.values() for _ in range(300)))
            for k in keys:
                commands += [('s', k, r.randrange(W)), ('g', r.choice(keys), 1)]
            for k in keys if order == 'first' else keys[::-1] if order == 'last' else r.sample(keys, len(keys)):
                commands += [('r', k), ('h', k), ('g', r.choice(keys), 1), ('e', r.randrange(len(keys)))]
            commands.append(('n',))
        yield f'remove the {order}', commands


QUEUE_KEYS = {
    'equal': lambda r, i: 7,
    'tiny': lambda r, i: r.randrange(4),
    'edge': lambda r, i: r.choice(EDGE),
    'small': lambda r, i: r.randrange(1000),
    'any': lambda r, i: r.randrange(W),
    'rising': lambda r, i: i,
    'falling': lambda r, i: W - 1 - i,
}


def queue_cases(r):
    drain = [('t',), ('r',)]
    yield 'empty queue', [('t',), ('n',), *drain * 2, ('n',), ('p', 0, 0), ('n',), *drain * 2, ('n',)]
    for size in range(1, 70):  # every shape of a small heap
        yield f'size {size}', [('p', r.randrange(size), r.randrange(3)) for _ in range(size)] + drain * (size + 1)
    for name, key in QUEUE_KEYS.items():
        for value in ('tiny', 'any', 'edge'):
            weights, n = r.choice([(50, 40, 10, 5, .02), (30, 60, 10, 5, 0), (80, 10, 10, 5, 0)]), r.choice([30, 300, 3000, 6000])
            commands = [(r.choices('prtnc', weights)[0], key(r, i), QUEUE_KEYS[value](r, i)) for i in range(n)]
            yield f'{name}, {value}', commands + drain * (sum(c[0] == 'p' for c in commands) + 1) + [('n',)]


def ordered_cases(r):
    top = W - 1
    yield 'empty map', [(c, k) for c in 'nmgabvwrnm' for k in (0, 1, top)]
    for i in range(150):
        span = r.choice([1, 2, 3, 5, 10, 40, 300])
        base = r.choice([0, top - span, r.getrandbits(63)])
        key = r.choice([lambda: r.choice(EDGE), lambda: base + r.randint(0, span), lambda: r.randint(0, min(span, 255)) << 56,
                        lambda: r.getrandbits(64)])
        weights = [r.choice([3, 9, 27]), r.choice([1, 3, 12]), 3, 1, 3, 3, .1, .1]
        yield f'small {i}', [(r.choices('srgnabvw', weights)[0], key(), r.choice([0, 1, top, r.getrandbits(64)]))
                             for _ in range(r.randint(1, 400))] + [('n',), ('m',), ('v',), ('w',)]
    for span in (1000, 30000, W):
        yield f'keys below {span}', [(r.choices('srgnab', [5, r.choice([2, 5]), 2, 1, 2, 2])[0], r.randrange(span), r.getrandbits(64))
                                     for _ in range(20000)] + [('n',), ('m',), ('v',), ('w',)]
    n = 6000
    for name, keys in {'rising': list(range(n)), 'falling': list(range(n, 0, -1)), 'equal': [5] * 99, 'high bits': [i << 46 for i in range(n)],
                       'zigzag': [i if i % 2 else 2 * n - i for i in range(n)], 'both ends': [i ^ (top * (i & 1)) for i in range(n)]}.items():
        half = keys[:len(keys) // 2]
        yield name, [*(('s', k, i) for i, k in enumerate(keys)), *(('g', k) for k in keys), ('v',), ('w',), *(('r', k) for k in half), ('n',),
                     ('a', 0), ('b', top), ('v',), *(('s', k ^ 1, 1) for k in half), ('v',), ('m',), *(('r', k ^ 1) for k in keys),
                     *(('r', k) for k in keys), ('n',), ('m',), ('v',)]
    yield 'window', [c for i in range(50, 15000) for c in (('s', i, i), ('r', i - 50), ('a', 0))] + [('n',), ('m',), ('v',)]


NEAR = [b + d for b in [0, 10, 2**16, 2**31, 2**32, 2**33, 2**52, 2**53, 2**63, W, 10**19, 2**63 + 2**62, W - 2**32, W - 2**10, W - 2**11]
        for d in range(-3, 4) if 0 <= b + d < W]


def wide_cases(r):
    def word():
        kind = r.randrange(6)
        if kind == 0:
            return r.choice(NEAR)
        if kind == 1:
            return r.getrandbits(r.randint(1, 64))
        if kind == 2:
            return r.choice([0, 1, 2**32 - 1, 2**31, 2**31 + 1, 2**32 - 2]) << 32 | r.choice([0, 1, 2**32 - 1, 2**31, 2**32 - 2])
        if kind == 3:
            return W - 1 - r.getrandbits(r.randint(1, 63))
        if kind == 4:
            return (W - 1 << r.randint(0, 63)) % W
        return r.getrandbits(64)

    def command():
        c = r.choice('maslddddxxpw')
        if c in 'asl':
            a, b, d, e = (word() for _ in range(4))
            return c, a, b, a if r.randrange(3) == 0 else d, b if r.randrange(5) == 0 else e
        h, l, d = word(), word(), word()
        if c == 'd' and d and r.randrange(2):  # next to a multiple of d, where a wrong digit shows
            x = d * (word() if r.randrange(3) else word() * W + word()) + r.randint(-2, 2)
            h, l = divmod(max(0, min(W**2 - 1, x)), W)
        elif c == 'd' and d and r.randrange(2):
            h %= d
        elif c == 'w' and r.randrange(2):
            h, l = divmod(min(W**2 - 1, 10**r.randint(0, 38) * r.randint(1, 9) + r.randint(-1, 1)), W)
        return c, h, l, d

    yield 'products', [('m', a, b) for a in NEAR for b in NEAR]
    yield 'quotients', [('d', h, l, d) for h in NEAR for l in NEAR[::9] for d in [0, *NEAR[1::2]]]
    for i in range(8):
        yield f'mixed {i}', [command() for _ in range(15000)]


BLOCKS = {'words': (words_model, words_cases), 'sort': (sort_model, sort_cases), 'map': (map_model, map_cases),
          'queue': (queue_model, queue_cases), 'ordered': (ordered_model, ordered_cases), 'wide': (wide_model, wide_cases)}


def text_of(commands, r):
    """The commands as a file. Blank and unknown lines, \\r\\n and a missing last newline must not matter."""
    end = r.choice(['\n', '\n', '\r\n'])
    noise = r.choice([0, 0, .1])
    lines = []
    for c in commands:
        lines.append(' '.join(map(str, c)))
        if noise and r.random() < noise:
            lines.append(r.choice(['', '', ' ', '\t', '# 5 7', '9 9', ' s 5 7']))
    return end.join(lines) + r.choice([end, end, '', end * 2])


def commands_of(name, text):
    """What an example program should read: a letter at the start of the line, then numbers, 0 if missing."""
    commands = [(line[0], [int(x) % W for x in re.findall('[0-9]+', line)]) for line in text.split('\n') if line[:1].isalpha()]
    return commands if name == 'sort' else [(c, (numbers + [0] * 4)[:4]) for c, numbers in commands]


def command_line(exe, arm64):
    return (['qemu-aarch64'] if arm64 and not NATIVE_ARM else []) + [str(exe)]


def build(source, exe, arm64):
    r = subprocess.run([FIREC, *(['--linux-arm64'] if arm64 else [])], input=(source + LIBRARY).encode(), capture_output=True)
    if r.returncode or not r.stdout:
        return f'{exe.name}: rejected: {r.stderr.decode()[-400:]}'
    exe.with_suffix('.o').write_bytes(r.stdout)
    if arm64 and not NATIVE_ARM:
        cc = ['aarch64-linux-gnu-gcc', '-static']
    else:
        cc = ['cc', '-no-pie'] if platform.system() == 'Linux' else ['cc']
    subprocess.run([*cc, exe.with_suffix('.o'), *RUNTIME, '-lm', '-pthread', '-o', exe], check=True, capture_output=True)
    return None


def run(exe, text, want, arm64):
    """None, or how the output differs from the lines in want."""
    try:
        r = subprocess.run(command_line(exe, arm64), input=text.encode(), capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        return 'does not end'
    got = r.stdout.decode().split('\n')
    if r.returncode == 0 and got == [*want, '']:
        return None
    if r.returncode:
        return f'exit status {r.returncode} {r.stderr.decode()[-200:]}'
    i = next((i for i, (g, w) in enumerate(zip(got, want)) if g != w), min(len(got), len(want)))
    return f'line {i + 1} of the output is {got[i:i + 1]} instead of {want[i:i + 1]}'[:600]


def check(job):
    """Run every step-th case of a block, from case number first on. Returns the number of commands and what is wrong."""
    name, first, step, exe, seed, arm64 = job
    model, cases = BLOCKS[name]
    count, r = 0, random.Random(f'{name} {seed}')
    for i, (case, commands) in enumerate(cases(r)):
        text = text_of(commands, r)
        if i % step != first:
            continue
        read = commands_of(name, text)
        count += len(read)
        problem = run(exe, text, model(read), arm64)
        if problem:
            return count, f'{name}, case "{case}", seed {seed}: {problem}'
    return count, None


# A program that uses every function of the six blocks. lengths is accepted only as long as the blocks promise the
# lengths and places that their headers name. sumOfHeader is the walk shown in the header of ordered.fire.
TOGETHER = r'''
def lengths(v: ByteBuf) : u64
  requires len(v) >= 8
:= {
  sortPairs(v);
  let x := byteBufGet64(v, 0);
  let m := wordsMake(3, x);
  let l := wordsLowerBound(m, x);
  if l * 8 < len(m) then byteBufGet64(m, l) +% byteBufGet64(m, 2) else len(v)
}
def total(b: Bytes, i: u64) : u64 := {
  let w := wordsMake(1, i);
  let x := wordsGet(b, i, 0) +% wordsLast(b, 0) +% wordsLast(w, 0);
  let y := mapSize(b) +% mapKey(b, i) +% mapValue(b, i) +% (if mapHas(b, i) then 1 else 0);
  let z := queueSize(b) +% queueKey(b) +% queueValue(b);
  let o := ordSize(b) +% ordKey(b, i) +% ordVal(b, i) +% ordFind(b, i) +% ordPrev(b, ordAtMost(b, i));
  let h := wideSubHigh(x, y, z, o) +% wideDivHigh(x, y);
  if wideLess(x, y, z, o) then h else count(mapRemove(byteBuf(0), i)) +% count(ordRemove(byteBuf(0), i))
}

def row(b: ByteBuf, v: Bytes) : ByteBuf := {
  for x in items(v) { append(b, f"{x} "); }
  if len(v) > 0 { setAt(b, len(b) -% 1, '\n'); }
  b
}

def main() : u64 uses [Io] := {
  let v := wordsMake(0, 0);
  for x in items(numbers(readStdin())) { push64(v, x); }
  let b := byteBuf(0);
  -- The sum of the squares
  let h := 0;
  let l := 0;
  for x in items(v) {
    h := wideAddHigh(h, l, mulHigh(x, x), x *% x);
    l +%= x *% x;
  }
  pushWide(b, h, l);
  push(b, '\n');
  -- The numbers by frequency
  let m := mapNew();
  for i in 0..count(v) {
    let k := wordsGet(v, i, 0);
    if i % 2 = 0 { mapAdd(m, k, 1); } else { mapSet(m, k, mapGet(m, k, 0) +% 1); }
  }
  let q := queueNew();
  for i in 0..mapSize(m) { queuePush(q, 0xffffffffffffffff - mapValue(m, i), mapKey(m, i)); }
  let d := wordsMake(0, 0);
  while queueSize(q) > 0 {
    push64(d, queueValue(q));
    queuePop(q);
  }
  b := row(b, d);
  -- The sum of the places of each number, by number
  let o := ordNew();
  for i in 0..count(v) {
    let k := wordsGet(v, i, 0);
    ordSet(o, k, ordGet(o, k, 0) +% i);
  }
  let p := ordAtLeast(o, 0);
  while p != 0 {
    append(b, f"{ordKey(o, p)} {ordVal(o, p)}\n");
    p := ordNext(o, p);
  }
  -- The numbers in order
  sort(v);
  b := row(b, v);
  append(b, f"{sumOfHeader(o)}\n");
  print(b)
}
'''


def together_model(v):
    count, last = {}, {}
    for i, x in enumerate(v):
        count[x] = count.get(x, 0) + 1
        last[x] = last.get(x, 0) + i
    lines = [str(sum(x * x for x in v) % W**2), ' '.join(map(str, sorted(count, key=lambda x: (-count[x], x)))),
             *(f'{x} {last[x]}' for x in sorted(last)), ' '.join(map(str, sorted(v))), str(sum(last.values()))]
    return [line for line in lines if line]


def readme_model(v):
    count = {x: v.count(x) for x in set(v)}
    return [f'{x} {count[x]}' for x in sorted(count, key=lambda x: (-count[x], x))][:10]


def from_headers(texts):
    """The code in the header comments: the last column of the tables, the lines `-- Example:`, the walk in ordered.fire."""
    for name, text in texts.items():
        head = text[:text.index('\n\n')]
        code = re.findall(r'^--   (?:.*\S)?  +(\S.*[;}])$', head, re.M) + re.findall(r'^-- Example: (.*;)$', head, re.M)
        assert code, f'{name}.fire: the header has no example'
        yield f'def example{name.title()}({"out: ByteBuf, a: u64, b: u64" if name == "wide" else ""}) : u64 := {{\n  ' + '\n  '.join(code).replace('...', 'len("");') + '\n  0\n}\n'
    walk = re.search(r'^--   let sum := 0;\n(--   .*\n)+', texts['ordered'], re.M)[0]
    yield f'def sumOfHeader(m: Bytes) : u64 := {{\n{re.sub("^--   ", "  ", walk, flags=re.M)}  sum\n}}\n'


def shape(texts):
    """What the files have in common, without which the README would be wrong."""
    for name, text in texts.items():
        assert text.count(f'\n{MARK}') == 1, f'{name}.fire: the line "{MARK.strip()}" must be there once'
        assert '"-- Example and test"' in text[:text.index('\n\n')], f'{name}.fire: the header is not complete'
        main = f'\ndef main() : u64 uses [Io] := print(run{name.title()}(readStdin()))\n'
        assert text.endswith(main) and text.count('def main()') == 1, f'{name}.fire: the last line is not {main.strip()!r}'


def from_readme(work):
    """The program of the README, put together with its own commands, its input and the output shown."""
    readme = (COOKBOOK / 'README.md').read_text()
    name, program = re.search(r'`(\w+\.fire)`:\n\n```fire\n(.*?)```', readme, re.S).groups()
    combine, use = re.findall(r'```sh\n(.*?)```', readme, re.S)
    shutil.copytree(COOKBOOK, work / 'examples/cookbook')
    (work / name).write_text(program)
    subprocess.run(['sh', '-ec', combine], cwd=work, check=True)
    source = (work / re.search(r'> (\S+)\n$', combine)[1]).read_text()
    return source, printed(use), re.search(r'```text\n(.*?)```', readme, re.S)[1].splitlines()


def printed(text):
    """What the printf command in a comment or in the README prints."""
    command = re.search(r"printf '.*'(?= \| \./)", text)[0]
    return subprocess.run(['sh', '-c', command], capture_output=True, text=True, check=True).stdout


def small_runs(texts, r):
    """(program, input, lines of the output): the examples in the comments, empty input, and both combined programs."""
    for name, text in texts.items():
        data = printed(text)
        want = BLOCKS[name][0](commands_of(name, data))
        shown = re.search(r'\n-- prints (.*)\n', text)[1]
        assert ' '.join(want) == shown, f'{name}.fire: the example prints {want}'
        yield from [(name, data, want), (name, '', []), (name, '\r\n\n \n', [])]
    for n in [0, 1, 2, 9, 10, 11, 48, 49, 50, 400, 3000]:
        v = [r.choice([r.randrange(9), r.randrange(100), r.choice(EDGE), r.getrandbits(64)]) for _ in range(n)]
        text = ''.join(f'{x}{r.choice([" ", ", ", chr(10), chr(13) + chr(10)])}' for x in v).rstrip(r.choice([' ', ' \r\n,']))
        yield 'together', text, together_model(v)
        yield 'readme', text, readme_model(v)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--arm64', action='store_true', help='run the Linux ARM64 code (under qemu-aarch64 elsewhere)')
    ap.add_argument('--seed', type=int, default=1)
    a = ap.parse_args()
    texts = {name: (COOKBOOK / f'{name}.fire').read_text() for name in BLOCKS}
    shape(texts)
    blocks = ''.join(t[:t.index(MARK)] for t in texts.values())
    examples = ''.join(t[t.index(f'\n{MARK}'):t.index('def main()')] for t in texts.values())
    with tempfile.TemporaryDirectory(prefix='fire-cookbook-') as d, ProcessPoolExecutor(os.cpu_count()) as pool:
        work = Path(d)
        source, data, shown = from_readme(work)
        sources = {'together': blocks + examples + ''.join(from_headers(texts)) + TOGETHER, 'readme': source, **texts}
        problems = [p for p in pool.map(build, sources.values(), [work / name for name in sources], [a.arm64] * len(sources)) if p]
        if problems:
            raise SystemExit('FAIL ' + '\n     '.join(problems))
        runs = [('readme', data, shown), *small_runs(texts, random.Random(a.seed))]
        results = pool.map(run, [work / name for name, _, _ in runs], [t for _, t, _ in runs], [w for _, _, w in runs], [a.arm64] * len(runs))
        problems = [f'{name}, input {text[:80]!r}: {p}' for (name, text, _), p in zip(runs, results) if p]
        if Path('/dev/full').exists():
            for name in sources:
                with open('/dev/full', 'wb') as full:
                    r = subprocess.run(command_line(work / name, a.arm64), input=b'w 1\nn\nl\n', stdout=full)
                if r.returncode == 0:
                    problems.append(f'{name}: a failed write is reported as success')
        parts = 4
        jobs = [(name, i, parts, work / name, a.seed, a.arm64) for i in range(parts) for name in BLOCKS]
        results = list(pool.map(check, jobs))
        problems += [p for _, p in results if p]
    if problems:
        raise SystemExit('FAIL ' + '\n     '.join(problems))
    print(f'cookbook: {len(BLOCKS)} blocks agree with Python on {sum(n for n, _ in results)} commands, alone and in one program, README example OK, '
          f'on {"Linux arm64" if a.arm64 else platform.system() + " " + platform.machine()}')


if __name__ == '__main__':
    main()
