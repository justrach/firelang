#!/usr/bin/env python3
"""Case generator for ouroboros-log.

gen.py hidden SEED   JSON list of [name, input]
gen.py perf SEED     one large input
gen.py public        JSON list with the examples of the spec
"""
import json
import random
import struct
import sys
import zlib

TOP = 1 << 64
PERF_BYTES = 6000000


def show(images):
    return f'{len(images)}\n' + ''.join(f'{len(i)} {bytes(i).hex()}\n' for i in images)


def record(seq, prev, payload):
    head = struct.pack('<IQI', len(payload), seq % TOP, prev)
    return head + struct.pack('<I', zlib.crc32(payload, zlib.crc32(head))) + payload


def chk_of(rec):
    return int.from_bytes(rec[16:20], 'little')


def chain(seq, payloads, prev=0):
    out = []
    for i, payload in enumerate(payloads):
        out.append(record(seq + i, prev, payload))
        prev = chk_of(out[-1])
    return out


def put(image, pos, data):
    for i, b in enumerate(data):
        image[(pos + i) % len(image)] = b
    return pos + len(data)


def get(image, pos, k):
    return bytes(image[(pos + i) % len(image)] for i in range(k))


def ground(r, n):
    """Background bytes of an image."""
    kind = r.randrange(4)
    if kind == 0:
        return bytearray(n)
    if kind == 1:
        return bytearray(b'\xff' * n)
    if kind == 2:
        return bytearray(r.choices(b'\0\0\0\1\2\24\x14', k=n))
    return bytearray(r.randbytes(n))


def fix(image, p, free):
    """Sets the 4 bytes at `free` so that the chk already stored at p becomes right."""
    length = int.from_bytes(get(image, p, 4), 'little')

    def error():
        return zlib.crc32(get(image, p, 16) + get(image, p + 20, length)) ^ int.from_bytes(get(image, p + 16, 4), 'little')

    put(image, free, bytes(4))
    want, basis = error(), []
    for bit in range(32):
        put(image, free, (1 << bit).to_bytes(4, 'little'))
        effect, mask = error() ^ want, 1 << bit
        for e, m in basis:
            if effect ^ e < effect:
                effect, mask = effect ^ e, mask ^ m
        if effect:
            basis = sorted(basis + [(effect, mask)], reverse=True)
    answer = 0
    for e, m in basis:
        if want ^ e < want:
            want, answer = want ^ e, answer ^ m
    put(image, free, answer.to_bytes(4, 'little'))
    assert want == 0 and error() == 0


def some_seq(r):
    return r.choice([r.randrange(1, 50), r.randrange(TOP - 40), (1 << 63) - r.randrange(4),
                     (1 << 32) - r.randrange(4), TOP - 1 - r.randrange(6)])


def payloads(r, k, most):
    return [r.randbytes(r.choice([0, 0, 1, 7, r.randrange(most + 1)])) for _ in range(k)]


# Each function below makes one small image.

def random_log(r, low=40, high=220, most=30, records=14):
    """A writer that goes round the ring, with new generations, gaps and damage."""
    image = ground(r, r.randrange(low, high))
    pos, seq, prev = r.randrange(len(image)), some_seq(r), r.choice([0, r.randrange(1 << 32)])
    for _ in range(r.randrange(2, records)):
        rec = record(seq, prev, r.randbytes(r.choice([0, 0, 1, 7, r.randrange(most)])))
        if len(rec) > len(image):
            continue
        pos = put(image, pos, rec)
        seq, prev = (seq + 1) % TOP, chk_of(rec)
        event = r.random()
        if event < 0.06:
            prev = r.randrange(1 << 32)
        elif event < 0.10:
            seq = (seq + r.choice([-1, 1, 5])) % TOP
        elif event < 0.13:
            pos += r.randrange(1, 4)
    if r.random() < 0.35:
        image[(pos - 1 - r.randrange(40)) % len(image)] ^= 1 << r.randrange(8)
    return image


def seam(r, before):
    """A chain whose record number `before` has its header cut by the end of the image, at a random place."""
    recs = chain(some_seq(r) // 2, payloads(r, before + r.randrange(1, 3), 12))
    image = ground(r, sum(map(len, recs)) + r.randrange(0, 30))
    put(image, -r.randrange(1, 20) - sum(map(len, recs[:before])), b''.join(recs))
    return image


def exact_fill(r, k):
    """k records that fill the image completely."""
    recs = chain(some_seq(r) // 2, payloads(r, k, 25), r.randrange(1 << 32))
    image = bytearray(sum(map(len, recs)))
    put(image, r.randrange(len(image)), b''.join(recs))
    return image


def too_long(r, excess):
    """A record of n + excess bytes that is right in every other way, over a small valid one."""
    n = r.randrange(60, 130)
    image, p = ground(r, n), r.randrange(n)
    put(image, p, struct.pack('<IQII', n + excess - 20, some_seq(r) | 1 << 40, 0, r.randrange(1 << 32)))
    if r.random() < 0.7:
        put(image, p + 26, record(r.randrange(1, 99), 0, r.randbytes(r.randrange(8))))
    fix(image, p, p + n - 4)
    return image


def overtake(r, over):
    """The last record runs over the first `over` bytes of the chain, without breaking any record."""
    recs = chain(some_seq(r) // 2, [r.randbytes(r.randrange(30)) for _ in range(r.randrange(1, 6))])
    used = sum(map(len, recs))
    n = used + 20 + r.randrange(20)
    image, p = ground(r, n), r.randrange(n)
    put(image, p, b''.join(recs))
    if over == 'first':
        over = r.randrange(1, len(recs[0]) + 1)
    elif over == 'more':
        over = min(used, len(recs[0]) + r.randrange(1, 24))
    length = n - used - 20 + over
    seq = int.from_bytes(recs[-1][4:12], 'little') + 1
    put(image, p + used, record(seq, chk_of(recs[-1]), get(image, p + used + 20, length)))
    return image


def two_laps(r, spill):
    """A chain that goes on for a second lap, inside the payload of its own first record."""
    seq = some_seq(r) // 2
    inner = [r.randbytes(r.randrange(6)) for _ in range(r.randrange(1, 5))]
    middle = [r.randbytes(r.randrange(20)) for _ in range(r.randrange(1, 5))]
    chk_first, chk_last = r.randrange(1 << 32), r.randrange(1 << 32)
    mid = chain(seq + 1, middle, chk_first)
    k = len(mid) + 1
    late = chain(seq + k + 1, inner, chk_last)
    room = sum(map(len, late)) + r.randrange(1, 9) + 20 * spill
    first = struct.pack('<IQII', 4 + room, seq, r.randrange(1 << 32), chk_first)
    head = first + bytes(4) + r.randbytes(room) + b''.join(mid)
    tail = r.randrange(4, 20)
    n = len(head) + 20 + tail
    image, p = ground(r, n), r.randrange(n)
    put(image, p, head)
    last = p + len(head)
    put(image, last, struct.pack('<IQII', tail + 24, seq + k, chk_of(mid[-1]), chk_last) + r.randbytes(tail))
    end = put(image, p + 24, b''.join(late))
    if spill:
        # One more record there, which runs into the header of the second one.
        length = p + 24 + room - end - 20 + r.randrange(1, 21)
        put(image, end, record(seq + k + 1 + len(late), chk_of(late[-1]), get(image, end + 20, length)))
    fix(image, p, p + 20)
    fix(image, last, last + 20)
    return image


def merge(r, over):
    """Two records with the same seq and chk that end at the same place, so both lead to the next record."""
    seq, chk = some_seq(r) // 2, r.randrange(1 << 32)
    short = struct.pack('<IQII', 4 + r.randrange(9), seq, r.randrange(1 << 32), chk)
    short += bytes(int.from_bytes(short[:4], 'little'))
    gap = r.randrange(4, 12)
    long = struct.pack('<IQII', gap + len(short), seq, r.randrange(1 << 32), chk) + r.randbytes(gap) + short
    recs = chain(seq + 1, payloads(r, r.randrange(1, 4), 15), chk)
    n = len(long) + sum(map(len, recs)) + 20 + r.randrange(20)
    image, p = ground(r, n), r.randrange(n)
    end = put(image, p, long + b''.join(recs))
    inner = p + 20 + gap
    fix(image, inner, inner + 20)
    fix(image, p, p + 20)
    if over:
        # One more record, which runs into the first bytes of the long one.
        length = p + n - end - 20 + r.randrange(1, 20 + gap + 1)
        put(image, end, record(seq + 1 + len(recs), chk_of(recs[-1]), get(image, end + 20, length)))
    return image


def copies(r, k):
    """The same chain at k places, and shorter chains with larger numbers."""
    recs = b''.join(chain(some_seq(r) // 2, payloads(r, r.randrange(1, 4), 9)))
    lone = record(TOP - 1 - r.randrange(9), 0, b'')
    image = bytearray()
    for _ in range(k):
        image += r.randbytes(r.randrange(9)) + recs
        if len(recs) > 60 and r.random() < 0.5:
            image += lone
    cut = r.randrange(len(image))
    return image[cut:] + image[:cut]


def rivals(r, seqs):
    """Chains of equal length whose last numbers are the given ones."""
    k, parts = r.randrange(1, 4), []
    for s in seqs:
        parts.append(b''.join(chain(s - k + 1, payloads(r, k, 6), r.randrange(1 << 32))) + r.randbytes(r.randrange(4)))
    r.shuffle(parts)
    image = b''.join(parts)
    cut = r.randrange(len(image))
    return bytearray(image[cut:] + image[:cut])


def number_edge(r):
    """A chain with right prev values whose numbers go past 2^64 - 1 and on from 0."""
    k = r.randrange(2, 8)
    recs = b''.join(chain(TOP - r.randrange(1, k), payloads(r, k, 8)))
    image = ground(r, len(recs) + r.randrange(20))
    put(image, r.randrange(len(image)), recs)
    return image


def bad_link(r, kind):
    """A chain with one wrong link in it; every record is valid."""
    seq, prev, parts = some_seq(r) // 2 + 5, 0, []
    k = r.randrange(3, 8)
    at = r.randrange(1, k)
    for i in range(k):
        if i == at:
            if kind == 'prev':
                prev ^= 1 << r.randrange(32)
            elif kind == 'zero':
                prev = 0
            elif kind == 'seq':
                seq += r.choice([-2, -1, 1, 1 << 32])
            else:
                parts.append(r.randbytes(r.randrange(1, 4)))
        parts.append(record(seq, prev, r.randbytes(r.randrange(9))))
        seq, prev = seq + 1, chk_of(parts[-1])
    image = b''.join(parts) + r.randbytes(r.randrange(9))
    cut = r.randrange(len(image))
    return bytearray(image[cut:] + image[:cut])


def nested(r):
    """A log inside the payload of a record of another log."""
    inner = b''.join(chain(some_seq(r) // 2, payloads(r, r.randrange(1, 5), 8)))
    outer = payloads(r, r.randrange(1, 4), 10)
    outer[r.randrange(len(outer))] = r.randbytes(r.randrange(5)) + inner + r.randbytes(r.randrange(5))
    recs = b''.join(chain(some_seq(r) // 2, outer))
    image = ground(r, len(recs) + r.randrange(12))
    put(image, r.randrange(len(image)), recs)
    return image


def huge_length(r, length):
    """A len that no image can hold, with a chk that is right for the header alone."""
    good = record(r.randrange(1, 9), 0, r.randbytes(r.randrange(9)))
    head = struct.pack('<IQI', length, r.randrange(100, TOP), 0)
    bad = head + struct.pack('<I', zlib.crc32(head))
    image = ground(r, r.randrange(60, 110))
    put(image, r.randrange(len(image)), r.choice([good + bad, bad + good, bad + bytes(3) + good]))
    return image


def damaged(r, byte):
    """Three records, one bit of the middle one flipped."""
    recs = chain(some_seq(r) // 2, [r.randbytes(5), r.randbytes(6), r.randbytes(r.randrange(9))])
    image = bytearray(b''.join(recs) + r.randbytes(r.randrange(9)))
    image[25 + byte] ^= 1 << r.randrange(8)
    cut = r.randrange(len(image))
    return image[cut:] + image[:cut]


def table_payload(r, count, step, limit):
    """count little-endian 32-bit multiples of step, all below limit."""
    out = bytearray(4 * count)
    out[0::4] = r.randbytes(count) if step == 1 else bytes(count)
    out[1::4] = r.randbytes(count)
    if limit > 1 << 16:
        top = limit >> 16
        out[2::4] = r.randbytes(count).translate(bytes(i % top for i in range(256)))
    return bytes(out)


def medium(r, n):
    image = ground(r, n)
    pos, seq, prev = r.randrange(n), some_seq(r) // 2, 0
    total = 0
    while total < n * 5 // 4:
        size = r.choice([0, 3, 40, r.randrange(n // 20), r.randrange(n // 6)])
        data = r.choice([r.randbytes(size), table_payload(r, size // 4, r.choice([1, 256]), 1 << 16)])
        rec = record(seq, prev, data)
        pos, total = put(image, pos, rec), total + len(rec)
        seq, prev = seq + 1, chk_of(rec) ^ (r.random() < 0.03)
    return image


def hidden(r):
    cases = []

    def add(name, images):
        cases.append([name, show(list(images))])

    for k in range(6):
        add(f'random-{k}', [random_log(r) for _ in range(15)])
    for k in range(2):
        add(f'random-tight-{k}', [random_log(r, 20, 70, 12, 9) for _ in range(20)])
    for k in range(2):
        add(f'random-long-{k}', [random_log(r, 400, 1500, 60, 60) for _ in range(5)])
    for k in range(3):
        add(f'header-seam-{k}', [seam(r, k) for _ in range(12)])
    for k in (1, 2, 5):
        add(f'exact-fill-{k}', [exact_fill(r, k) for _ in range(8)])
    add('too-long-by-1', [too_long(r, 1) for _ in range(5)])
    add('too-long-inside-header', [too_long(r, e) for e in range(2, 17)])
    add('too-long-over-chk', [too_long(r, e) for e in (17, 18, 19, 20, 21, 30)])
    for k in range(3):
        add(f'overtake-first-{k}', [overtake(r, 'first') for _ in range(6)])
    add('overtake-more', [overtake(r, 'more') for _ in range(8)])
    for k in (1, 2, 20):
        add(f'overtake-by-{k}', [overtake(r, k) for _ in range(4)])
    for k in range(2):
        add(f'two-laps-{k}', [two_laps(r, False) for _ in range(6)])
    add('two-laps-spill', [two_laps(r, True) for _ in range(12)])
    add('merge', [merge(r, False) for _ in range(8)])
    add('merge-over', [merge(r, True) for _ in range(8)])
    for k in (2, 3, 6):
        add(f'copies-{k}', [copies(r, k) for _ in range(6)])
    half = 1 << 63
    add('rivals-near-2-63', [rivals(r, s) for s in ([half - 1, half], [half, half + 1], [half + 7, half - 7, 9])])
    add('rivals-near-2-64', [rivals(r, s) for s in ([TOP - 1, 5], [TOP - 1, half - 1], [TOP - 2, TOP - 1, 77])])
    add('rivals-near-2-32', [rivals(r, s) for s in ([1 << 32, (1 << 32) - 1], [(5 << 32) + 4, (4 << 32) + 5])])
    add('rivals-near-2-53', [rivals(r, s) for s in ([1 << 53, (1 << 53) + 1], [TOP - 1025, TOP - 1024, TOP - 1026])])
    for k in range(3):
        add(f'last-number-{k}', [number_edge(r) for _ in range(5)])
    for kind in ('prev', 'zero', 'seq', 'gap'):
        add(f'bad-link-{kind}', [bad_link(r, kind) for _ in range(8)])
    for k in range(2):
        add(f'nested-{k}', [nested(r) for _ in range(8)])
    word = 1 << 32
    add('huge-length', [huge_length(r, v) for v in (word - 1, word - 19, word - 20, word - 21, word // 2, word // 2 - 1, 1 << 24)])
    add('damaged-header', [damaged(r, b) for b in range(20)])
    add('damaged-payload', [damaged(r, b) for b in range(20, 26)])
    lone = record(some_seq(r), r.randrange(1 << 32), b'')
    add('tiny', [r.randbytes(n) for n in range(1, 22)] + [bytes(19), lone[:19], lone, lone + b'\0'])
    add('twenty-rotated', [lone[c:] + lone[:c] for c in range(20)])
    add('flat', [bytes([b]) * n for b in (0, 1, 255) for n in (1, 20, 36, 200)])
    add('no-images', [])
    add('many-small', [random_log(r, 1, 60, 8, 5) for _ in range(400)])
    add('medium-3000', [medium(r, 3000)])
    add('medium-20000', [medium(r, 20000), medium(r, 9999)])
    return cases


def perf(r):
    n = PERF_BYTES
    parts, prev = [], r.randrange(1 << 32)
    seq = r.randrange(1 << 62, 1 << 63)
    total = 0

    def write(data):
        nonlocal prev, seq, total
        parts.append(record(seq, prev, data))
        prev, seq, total = chk_of(parts[-1]), seq + 1, total + len(parts[-1])

    inner = b''.join(chain(r.randrange(1 << 63, TOP - n), [r.randbytes(r.randrange(4)) for _ in range(30000)]))
    tables = [table_payload(r, r.randrange(150000, 170000), step, n) for step in (1, 256, 256)]
    tables[1] = tables[1][:200000] + inner + tables[1][200000:]
    for table in tables:
        for _ in range(r.randrange(45000, 47000)):
            write(r.randbytes(r.randrange(6)))
        write(table)
    while total < n - 60:
        write(r.randbytes(r.randrange(6)))
    # The last record ends inside the first one.
    over = r.randrange(1, 16)
    ring = b''.join(parts)
    length = n - total - 20 + over
    write(r.randbytes(length - over) + ring[:over])
    ring += parts[-1][:-over]
    cut = r.randrange(n)
    return f'1\n{n} {(ring[cut:] + ring[:cut]).hex()}\n'


def public():
    first = bytearray(b'\x2a' * 60)
    put(first, 47, b''.join(chain(7, [b'hi', b''], 5)))
    second = bytearray(b''.join(chain(300, [b'\1\2\3', b'', b'\4'])))
    second[23 + 12] ^= 1
    return [['example-1', show([first, bytes(19)])], ['example-2', show([second])]]


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    if mode == 'public':
        print(json.dumps(public()))
    elif mode == 'hidden':
        print(json.dumps(hidden(random.Random(int(sys.argv[2])))))
    elif mode == 'perf':
        sys.stdout.write(perf(random.Random(int(sys.argv[2]))))
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
