"""Input generator for tail-unpacker.

gen.py public | gen.py hidden SEED | gen.py perf SEED
"""
import json
import random
import sys

M64 = (1 << 64) - 1
DMAX = 1 << 26


def varint(v, width=0):
    """Little-endian base 128; a larger width pads with redundant zero groups."""
    out = bytearray()
    while v > 127:
        out.append(v & 127 | 128)
        v >>= 7
    out.append(v)
    while len(out) < width:
        out[-1] |= 128
        out.append(0)
    return bytes(out)


def head(kind, length, width=0):
    if length < 127:
        return bytes([kind << 7 | length])
    return bytes([kind << 7 | 127]) + varint(length - 127, width)


class Stream:
    """Builds a token stream and keeps track of the decoded size."""

    def __init__(self, r):
        self.r, self.b, self.size, self.last = r, bytearray(), 0, 0

    def lit(self, length, width=0, data=None):
        self.b += head(0, length, width) + (self.r.randbytes(length) if data is None else data)
        self.size += length
        return self

    def copy(self, length, dist, lw=0, dw=0):
        self.b += head(1, length, lw) + varint(dist, dw)
        self.size += length
        self.last = dist or self.last
        return self

    def raw(self, data):
        self.b += data
        return self

    def random(self, tokens, lits, lens, alphabet=256):
        r = self.r
        for _ in range(tokens):
            if self.size == 0 or r.random() < 0.45:
                n = r.choice(lits)
                self.lit(n, data=bytes(r.randrange(alphabet) for _ in range(n)))
            else:
                d = r.choice([1, 2, 3, self.size, r.randint(1, self.size), 0 if self.last else 1])
                self.copy(r.choice(lens), min(d, self.size))
        return self

    def done(self, delta=0):
        return max(0, self.size + delta), bytes(self.b)


def text(streams):
    lines = [str(len(streams))]
    for size, data in streams:
        lines.append(f'{size} {len(data)}' + (' ' + data.hex() if data else ''))
    return '\n'.join(lines) + '\n'


PUBLIC = [
    ['example-1', text([
        (12, bytes.fromhex('0261628a02')),
        (10, bytes.fromhex('026162860201630164')),
        (130, bytes.fromhex('0161ff820001')),
    ])],
    ['example-2', text([
        (0, b''),
        (6, bytes.fromhex('0261628403')),
        (6, bytes.fromhex('0261628301')),
    ])],
]


def hidden(seed):
    r = random.Random(f'tail-unpacker {seed}')
    S = lambda: Stream(r)
    cases = []
    add = lambda name, *streams: cases.append([name, text(list(streams))])
    small = [0, 1, 1, 2, 3, 5, 9]

    # Small random streams, valid and damaged.
    for i in range(5):
        add(f'random-small-{i}', *(S().random(r.randint(1, 7), small, small, 3).done() for _ in range(12)))
    for i in range(3):
        add(f'random-wide-{i}', *(S().random(r.randint(5, 40), [1, 4, 30, 126, 127, 128, 200],
                                             [1, 5, 40, 126, 127, 128, 255, 300]).done() for _ in range(6)))
    for i in range(3):
        streams = []
        for _ in range(15):
            size, data = S().random(r.randint(2, 6), small, small, 3).done()
            data = bytearray(data)
            data[r.randrange(len(data))] = r.choice([0, 1, 2, 126, 127, 128, 129, 255, r.randrange(256)])
            streams.append((size, bytes(data)))
        add(f'one-byte-changed-{i}', *streams)
    for i in range(2):
        size, data = S().random(6, small + [130], small + [130], 4).done()
        add(f'every-prefix-{i}', *((size, data[:k]) for k in range(len(data) + 1)))
    add('random-bytes', *((r.randint(0, 60), bytes(r.choice([r.randrange(8), r.randrange(256), 128 + r.randrange(8)])
                                                   for _ in range(r.randint(1, 12)))) for _ in range(40)))

    # Empty things.
    add('no-streams')
    add('empty-streams', (0, b''), (1, b''), (0, b''), (DMAX, b''), (0, b'\0'), (0, b'\0\0\0'), (0, b'\x80\x01'),
        (0, b'\x80\0'))
    add('zero-length-tokens', S().lit(0).lit(3).lit(0).copy(0, 3).copy(4, 0).lit(0).done(),
        S().lit(2).copy(0, 2).copy(3, 0).copy(0, 1).copy(2, 0).done(),
        S().lit(4).copy(0, 5).done(), S().lit(4).copy(0, 0).done(), S().copy(0, 1).done())
    add('zero-length-tail', *(S().lit(k).copy(k * 3, k).raw(bytes(r.randint(1, 9))).done() for k in range(1, 9)))

    # Declared size.
    for name, delta in ('size-short-by-one', 1), ('size-over-by-one', -1):
        add(name, *(S().random(r.randint(2, 8), small[1:], small[1:], 5).done(delta) for _ in range(8)))
    add('size-over-late', *(S().lit(6).copy(20, r.randint(1, 6)).lit(k).copy(9, 4).done(-9 - k) for k in range(1, 7)))
    add('size-large-short', (DMAX, S().lit(9).copy(r.randint(1000, 90000), 7).done()[1]),
        (1 << 23, S().lit(3).copy((1 << 23) - 2, 1).done()[1]), (1 << 24, S().lit(3).copy(1 << 24, 2).done()[1]))

    # Margin: where the peak is.
    add('margin-literals-only', *(literal_run(S(), [1] * k) for k in (1, 2, 7, 40)),
        literal_run(S(), [126, 127, 128]), literal_run(S(), [0, 0, 5]))
    for i in range(3):
        streams = []
        for _ in range(8):
            s = S().lit(r.randint(1, 5))
            for _ in range(r.randint(1, 4)):
                s.copy(r.randint(1, 40), r.randint(1, s.size))
                for _ in range(r.randint(0, 12)):
                    s.lit(r.randint(0, 3))
            streams.append(s.done())
        add(f'margin-middle-{i}', *streams)
    add('margin-one-byte-copies', *(short_copies(S(), k) for k in (1, 2, 3, 10, 50)))
    add('margin-two-peaks', *(two_peaks(S(), r.randint(5, 60), k) for k in (-1, 0, 1, 2)))
    add('margin-copy-last', *(S().lit(k).copy(r.randint(2, 200), r.randint(1, k), r.randint(0, 5), r.randint(0, 5)).done()
                              for k in range(1, 9)))
    add('margin-long-headers', *(S().lit(3).copy(130 + k, 3, 10, 10).copy(k, 0, 0, 10).lit(k).copy(127, 1, k).done()
                                 for k in range(1, 9)))

    # Length seams.
    seams = [125, 126, 127, 128, 129, 253, 254, 255, 256, 127 + 16383, 127 + 16384]
    add('length-seams-literal', *(S().lit(k).done() for k in seams))
    add('length-seams-copy', *(S().lit(3).copy(k, r.randint(1, 3)).lit(1).done() for k in seams))
    add('literal-past-end', *((k, S().lit(k).b[:-1]) for k in (1, 2, 126, 127, 128, 300)),
        (9, b'\5abcd'), (9, b'\1a\x7f'), (9, b'\1a\x7f\0'))

    # Overlap.
    for i in range(2):
        streams = []
        for d in (1, 2, 3, 4, 7, 8, 9, r.randint(10, 40)):
            s = S().lit(d + r.randint(0, 3))
            for n in (d - 1, d, d + 1, 2 * d, 3 * d + r.randint(0, d)):
                s.copy(n, d)
            streams.append(s.done())
        add(f'overlap-{i}', *streams)
    add('overlap-long', *(S().lit(d).copy(r.randint(20000, 90000), d).lit(2).done() for d in (1, 3, 8, 31)))

    # Distances.
    add('distance-reach', *(S().lit(k).copy(3, k + e).done() for k in (1, 2, 5) for e in (0, 1)),
        *(S().lit(2).copy(r.randint(3, 90), 2).copy(4, 0 if e is None else e).done() for e in (None, 1)),
        *(full_reach(S(), e) for e in (0, 1, 2)))
    add('distance-huge', *(S().lit(5).copy(3, d).done() for d in
                           ((1 << 32) + 2, (1 << 63) + 1, M64, M64 - 4, 1 << 63, 1 << 32, (1 << 16) + 1)))
    for i in range(2):
        streams = []
        for _ in range(8):
            s = S().lit(r.randint(4, 9))
            for _ in range(r.randint(2, 7)):
                t = r.random()
                if t < 0.3:
                    s.lit(r.randint(0, 4))
                elif t < 0.6 and s.last:
                    s.copy(r.randint(0, 9), 0)
                else:
                    s.copy(r.randint(0, 9), r.randint(1, s.size))
            streams.append(s.done())
        add(f'distance-reuse-{i}', *streams)
    for i in range(3):
        n, d = r.randint(3, 9), r.randint(1, 3)
        add(f'distance-reuse-none-{i}', S().lit(n).copy(5, d).done(), S().lit(n).copy(5, 0).done(),
            S().lit(n).lit(2).copy(0, 0).done(), S().lit(n).copy(2, d).copy(3, 0).done(), S().lit(4).copy(2, 0).done())

    # Varints.
    add('varint-padded', *(S().lit(3).copy(127 + k, r.randint(1, 3), w, 0).copy(5, 2, 0, w).copy(4, 0, 0, w).done()
                           for k in (0, 1, 200) for w in (2, 3, 9, 10)))
    add('varint-too-long', *(S().lit(3).copy(4, 2, 0, w).done() for w in (10, 11, 12)),
        *(S().lit(3).copy(130, 2, w).done() for w in (10, 11, 20)), *(S().lit(130, w).done() for w in (10, 11)))
    for i in range(5):
        k, d = r.randint(0, 40), r.randint(1, 5)
        top = lambda v, t: varint(v, 10)[:9] + bytes([t])
        add(f'varint-tenth-byte-{i}', *((5 + 127 + k, S().lit(5).raw(b'\xff' + top(k, t)).raw(bytes([d])).b)
                                        for t in (0, 1, 2, 3, 64, 126, 127, 128, 130)),
            *((9, S().lit(5).raw(b'\x84' + top(d, t)).b) for t in (0, 1, 2, 4, 127, 128)),
            *((127 + k, S().raw(b'\x7f' + top(k, t)).raw(r.randbytes(127 + k)).b) for t in (0, 2, 128)))
    add('varint-cut', *((200, S().lit(2).raw(x).b) for x in (b'\xff', b'\xff\x80', b'\xff\x05', b'\xff\x05\x80',
                                                              b'\x85', b'\x85\x80\x80', b'\x7f\x80', b'\xff' + b'\xff' * 9)))
    for i in range(3):
        k, n, d = r.randint(0, 30), r.randint(3, 9), r.randint(1, 3)
        wrap = M64 + 1 - 127 + k       # 127 + wrap is k modulo 2^64
        add(f'length-wrap-{i}', (n + k, S().lit(n).raw(b'\xff' + varint(wrap) + varint(d)).b),
            (n + k, S().lit(n).raw(b'\x7f' + varint(wrap) + r.randbytes(k)).b),
            (n, S().lit(n).raw(b'\xff' + varint(M64 + 1 - 127) + varint(d)).b))
    lengths = [M64, M64 - 126, M64 - 127, (1 << 63) - 127, (1 << 63), (1 << 64) - 200, (1 << 32) - 127 + 4,
               (1 << 32) + 4, (1 << 31) - 127, DMAX]
    add('length-huge-copy', *((n, S().lit(4).copy(127 + e, 2).b) for e in lengths for n in (8, 135)))
    add('length-huge-literal', *((n, S().lit(4).raw(b'\x7f' + varint(e) + r.randbytes(140)).b)
                                 for e in lengths for n in (8, 135)))

    # Larger mixes.
    add('many-streams', *(S().random(r.randint(0, 6), small, small, 3).done(r.choice([0, 0, 0, 0, 1, -1]))
                          for _ in range(400)))
    add('medium', *(S().random(3000, list(range(1, 30)), list(range(1, 60)) + [127, 500]).done() for _ in range(2)))
    return cases


def literal_run(s, lengths):
    for n in lengths:
        s.lit(n)
    return s.done()


def short_copies(s, k):
    """Copies that take more stream bytes than they produce."""
    s.lit(2).copy(9, 2)
    for _ in range(k):
        s.copy(1, 2)
    return s.done()


def two_peaks(s, n, k):
    """The second copy ends k above the level the first one reached."""
    s.lit(3).copy(n, 2)
    for _ in range(5):
        s.lit(1)
    return s.copy(7 + k, 1).lit(1).lit(1).done()


def full_reach(s, e):
    s.lit(3).copy(20, 3).lit(2)
    return s.copy(30, s.size + e).done()


def perf(seed):
    r = random.Random(f'tail-unpacker perf {seed}')
    rnd = r.random
    pool = r.randbytes(1 << 16)
    streams = []
    for target in (DMAX - r.randrange(4000), 9000000 + r.randrange(4000), 2000000 + r.randrange(4000)):
        s = Stream(r).lit(64)
        b, size = s.b, s.size
        while size < target - 60000:
            x = rnd()
            if x < 0.55:
                n = 1 + int(rnd() * (6 if x < 0.4 else 25))
                at = int(rnd() * 65000)
                b.append(n)
                b += pool[at:at + n]
                size += n
            elif x > 0.9999:        # incompressible stretch
                n = 2000 + int(rnd() * 30000)
                b += head(0, n) + pool[:n]
                size += n
            y = rnd()
            n = 4 + int(rnd() * 28) if y < 0.6 else 32 + int(rnd() * 95) if y < 0.9 else 127 + int(rnd() * 1100)
            b += head(1, n)
            z = rnd()
            if z < 0.12:
                d = 1 + int(rnd() * 12)
            elif z < 0.22 and size > 200:
                d = 0
            elif z < 0.75:
                d = 1 + int(rnd() * min(size, 30000))
            else:
                d = 1 + int(rnd() * min(size, 3000000))
            b += varint(d)
            size += n
        s.size = size
        tail = r.randint(500, 3000)
        s.copy(target - tail - size, 5)
        for _ in range(tail):       # one-byte runs, so that the margin is not zero
            s.lit(1)
        streams.append(s.done())
    size, data = streams[2]
    streams[2] = size, data + b'\x81\x01'    # one byte too many, found at the very end
    streams.insert(1, Stream(r).lit(50).done())
    return text(streams)


def main():
    if sys.argv[1] == 'public':
        print(json.dumps(PUBLIC))
    elif sys.argv[1] == 'hidden':
        print(json.dumps(hidden(int(sys.argv[2]))))
    else:
        sys.stdout.write(perf(int(sys.argv[2])))


main()
