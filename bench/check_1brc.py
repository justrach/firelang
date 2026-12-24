#!/usr/bin/env python3
"""The One Billion Row program of bench/1brc against an exact Python version, on random small files.

Names have 1 to 100 bytes, mostly around the lengths where the program changes its way (8, 16 and
32 bytes), with bytes that its search for `;` could take for one. Every temperature occurs. Files
that break the rules of the format must end with exit status 0 or 2, not with a crash or a hang.
"""
import argparse
import random
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAFE = [bytes([c]) for c in range(1, 256) if c not in (10, 59)]


def exact(data: bytes) -> bytes:
    """Integers only; a mean halfway between two tenths goes up."""
    d: dict[bytes, list[int]] = {}
    for line in data.split(b'\n'):
        if line:
            name, t = line.rsplit(b';', 1)
            v = int(t.replace(b'.', b''))
            e = d.setdefault(name, [v, v, 0, 0])
            e[:] = min(e[0], v), max(e[1], v), e[2] + v, e[3] + 1
    f = lambda v: (b'-' if v < 0 else b'') + b'%d.%d' % (abs(v) // 10, abs(v) % 10)
    return b'{' + b', '.join(n + b'=' + f(lo) + b'/' + f((2 * s + k) // (2 * k)) + b'/' + f(hi)
                             for n, (lo, hi, s, k) in sorted(d.items())) + b'}\n'


def number(r: random.Random) -> bytes:
    v = r.randrange(-999, 1000) if r.random() < .7 else r.choice([-999, -10, -1, 0, 1, 10, 999])
    return (b'-' if v < 0 or v == 0 and r.random() < .3 else b'') + b'%d.%d' % (abs(v) // 10, abs(v) % 10)


def name(r: random.Random) -> bytes:
    k = r.randrange(6)
    if k == 0:      # lengths at the edges, few different bytes
        return bytes(r.choice(b'ab') for _ in range(r.choice([1, 7, 8, 9, 15, 16, 17, 31, 32, 33, 99, 100])))
    if k == 1:      # the same start
        return b'0123456789abcdef' * r.randrange(1, 4) + b'%d' % r.randrange(3000)
    if k == 2:      # bytes near `;`, and 0xbb, which is `;` with the highest bit
        return bytes(r.choice(b'\0\xbb\x3a\x3c\xffa') for _ in range(r.randrange(1, 40)))
    if k == 3:
        return ''.join(r.choice('éüœŁğ日本東京ễ»😀ab ') for _ in range(r.randrange(1, 20))).encode()
    return b''.join(r.choice(SAFE) for _ in range(r.randrange(1, 101 if k == 4 else 20)))


def rows(r: random.Random, n: int, names: int) -> bytes:
    pool = [name(r) for _ in range(names)]
    return b'\n'.join(r.choice(pool) + b';' + number(r) for _ in range(n)) + r.choice([b'\n', b''])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--files', type=int, default=60)
    a = ap.parse_args()
    r = random.Random(a.seed)
    with tempfile.TemporaryDirectory(prefix='fire-1brc-') as tmp:
        exe, path = Path(tmp) / '1brc', Path(tmp) / 'rows.txt'
        subprocess.run([ROOT / 'firec', 'build', '--release', ROOT / 'bench/1brc/1brc.fire', '-o', exe], check=True, cwd=ROOT)

        def run(data: bytes) -> subprocess.CompletedProcess:
            path.write_bytes(data)
            return subprocess.run([exe, path], capture_output=True, timeout=60)

        tenths = [f'{"-" if v < 0 else ""}{abs(v) // 10}.{abs(v) % 10}'.encode() for v in range(-999, 1000)]
        files = [b'', b'x;-0.0', b'a;1.0\n', b'a;0.1\na;0.2\nb;-0.1\nb;-0.2\nc;-0.1\nc;0.0\n',
                 b'\n'.join(b'n%d;%s' % (i % 7, t) for i, t in enumerate(tenths))]
        files += [rows(r, r.choice([3, 50, 400, 5000]), r.choice([1, 3, 50, 1000])) for _ in range(a.files)]
        files += [rows(r, 70_000, 200), rows(r, 40_000, 10_000)]      # more than one segment
        for i, data in enumerate(files):
            got = run(data)
            assert got.returncode == 0 and got.stdout == exact(data), f'file {i} of seed {a.seed}: {got.returncode} {got.stderr[:200]}'
        for i in range(a.files):
            data = bytearray(rows(r, 200, 20))
            for _ in range(r.randrange(1, 40)):
                at = r.randrange(len(data))
                data[at:at + r.choice([0, 1, 1, 20])] = bytes([r.choice(b';\n.-0\0\xff')])
            assert run(bytes(data) if i % 4 else r.randbytes(2000)).returncode in (0, 2), f'broken file {i} of seed {a.seed}'
        assert run(b'\n'.join(b'%d;1.0' % i for i in range(20_000))).returncode == 2, 'too many names must be an error'
    print(f'1brc: {len(files)} files have the exact result, {a.files} broken files end normally')


if __name__ == '__main__':
    main()
