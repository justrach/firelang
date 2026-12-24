#!/usr/bin/env python3
"""Case generator for chunk-redactor.

gen.py hidden SEED   JSON list of [name, input]
gen.py perf SEED     one large input
gen.py public        JSON list with the examples of the spec
"""
import json
import random
import sys

EXAMPLES = [
    ['example-1', '2 3\n6162\n626364\n7861\n62636263\n64\n'],
    ['example-2', '1 3\n616161\n61616161\n-\n62\n'],
]


def show(patterns, chunks):
    lines = [f'{len(patterns)} {len(chunks)}']
    lines += [p.hex() for p in patterns]
    lines += [c.hex() or '-' for c in chunks]
    return '\n'.join(lines) + '\n'


def word(r, alphabet, n):
    return bytes(r.choices(alphabet, k=n))


def split(r, text, sizes):
    """Cuts the text into chunks whose lengths are drawn from sizes."""
    chunks, i = [], 0
    while i < len(text):
        n = r.choice(sizes)
        chunks.append(text[i:i + n])
        i += n
    return chunks


def weave(r, patterns, alphabet, n):
    """Text made of whole patterns, patterns that are cut short, and random bytes."""
    out = b''
    while len(out) < n:
        kind = r.random()
        if patterns and kind < 0.35:
            out += r.choice(patterns)
        elif patterns and kind < 0.75:
            p = r.choice(patterns)
            out += p[:r.randrange(len(p) + 1)]
        else:
            out += word(r, alphabet, r.randrange(1, 4))
    return out[:n]


def hidden(r):
    cases = []

    def add(name, patterns, chunks):
        cases.append([name, show(patterns, chunks)])

    # Small random cases over small alphabets.
    for k in range(6):
        ps = [word(r, b'ab', r.randrange(1, 6)) for _ in range(r.randrange(1, 5))]
        add(f'random-ab-{k}', ps, split(r, weave(r, ps, b'ab', r.randrange(20, 90)), [0, 1, 1, 2, 3, 5]))
    for k in range(6):
        ps = [word(r, b'ab*', r.randrange(2, 7)) for _ in range(r.randrange(2, 6))]
        add(f'random-star-{k}', ps, split(r, weave(r, ps, b'ab*x', r.randrange(30, 120)), [0, 1, 1, 2, 3, 7]))
    for k in range(4):
        ps = [word(r, b'abcd', r.randrange(2, 9)) for _ in range(r.randrange(5, 20))]
        add(f'random-abcd-{k}', ps, split(r, weave(r, ps, b'abcd', r.randrange(200, 600)), [1, 2, 3, 8, 20]))
    for k in range(3):
        edge = bytes([0, 1, 0x29, 0x2a, 0x2b, 0x7f, 0x80, 0xfe, 0xff])
        ps = [word(r, edge, r.randrange(1, 5)) for _ in range(r.randrange(4, 12))]
        add(f'random-bytes-{k}', ps, split(r, weave(r, ps, edge, 300), [0, 1, 2, 5, 9]))

    # Empty things.
    add('nothing', [], [])
    add('no-chunks', [b'ab', b'c'], [])
    add('no-patterns', [], split(r, word(r, range(256), 80), [0, 1, 7]))
    add('only-empty-chunks', [b'a'], [b'', b'', b''])
    add('empty-chunks-between', [b'abc', b'ab'], [b'', b'a', b'', b'', b'b', b'', b'c', b'', b'a', b'b', b'', b''])

    # Families of nested prefixes, fed byte by byte and with random cuts.
    for k in range(3):
        w = word(r, b'ab', r.randrange(12, 40))
        cuts = sorted(r.sample(range(1, len(w)), 4))
        ps = [w[:c] for c in cuts] + [w]
        r.shuffle(ps)
        text = b''.join(w[:r.randrange(1, len(w) + 1)] + r.choice([b'', b'a', b'b', b'z']) for _ in range(14))
        add(f'prefix-family-{k}', ps, split(r, text, [1] if k == 0 else [1, 2, 4, 9]))

    # Periodic patterns, a short unit against a long run with another last byte.
    for k, unit in enumerate([b'a', b'ab', b'aab', b'a*']):
        m = r.randrange(6, 16)
        ps = [unit, unit * m + b'c', unit * (m // 2) + b'd']
        text = b''
        for _ in range(7):
            text += unit * r.randrange(1, m + 4) + r.choice([b'c', b'd', b'x', unit[:1]])
        add(f'periodic-{k}', ps, split(r, text, [1, 1, 2, 5]))

    # A waiting prefix that holds shorter matches and plain bytes inside.
    for k in range(3):
        mid = word(r, b'pq', r.randrange(3, 9))
        ps = [b'xx' + mid + b'xxyxxz', b'xx', b'y', mid[:2]]
        text = b''.join((b'xx' + mid + b'xxyxxz')[:r.randrange(2, len(mid) + 9)] + r.choice([b'', b'x', b'!'])
                        for _ in range(9))
        add(f'inner-match-{k}', ps, split(r, text, [1, 2, 3]))

    # The text ends while a longer pattern is still possible.
    ps = [b'abcabcabd', b'abc', b'b']
    add('open-end-match', ps, [b'zab', b'cab', b'cab'])
    add('open-end-plain', [b'secret-key'], [b'my secret', b'-secret', b'-ke'])
    add('open-end-stars', [b'***!', b'*?'], [b'*', b'*', b'*', b'*', b'!', b'*', b'*'])
    add('longer-than-text', [word(r, b'ab', 200)], split(r, word(r, b'ab', 50), [3, 4]))

    # Duplicates, single bytes, everything masked.
    add('duplicates', [b'aba', b'ab', b'aba', b'ab', b'aba'], split(r, word(r, b'ab', 60), [1, 2]))
    singles = r.sample(range(256), 64)
    add('single-bytes', [bytes([b]) for b in singles], split(r, word(r, range(256), 400), [0, 1, 5, 30]))
    add('all-masked', [b'a', b'aa', b'aaaa'], split(r, b'a' * r.randrange(40, 60), [1, 2, 3]))
    add('one-chunk', [b'abab', b'ba', b'babb'], [word(r, b'ab', 300)])

    # Patterns of the largest size, whole and one byte short.
    for k, alphabet in enumerate([b'a', b'ab', range(256), b'*a']):
        w = word(r, alphabet, 256)
        ps = [w, w[:255], w[1:9], w[:128] + b'!'] if k else [w, w[:3], w[:200] + b'b']
        text = b''.join(r.choice([b'', b'-', b'a']) + w[:n] for n in [256, 255, 254, 256, 130, 256, 200, 3])
        add(f'longest-{k}', ps, split(r, text, [1, 7, 64, 100] if k else [1, 2, 3]))

    # The full number of patterns with a longer text.
    for k in range(4):
        stem = word(r, b'abc', 250)
        ps = [stem[:r.randrange(1, 251)] + word(r, b'abc', r.randrange(1, 7)) for _ in range(32)]
        ps += [word(r, b'abc', r.randrange(3, 10)) for _ in range(32)]
        add(f'full-set-{k}', ps, split(r, weave(r, ps, b'abc', 5000), [1, 2, 3] if k % 2 else [1, 40, 300, 700]))
    return cases


def perf(r):
    """Long waiting prefixes with short matches inside, first in tiny chunks, then in large ones."""
    letters = b'abcd'
    units = [b'a', b'ab', b'abc', b'aab', b'cd', b'dcc', b'bd', b'bbd']
    ps = list(units)
    for u in units:
        ps.append((u * 256)[:r.randrange(240, 256)] + b'*')
        ps.append((u * 256)[:r.randrange(120, 200)] + b'!')
    stems = [word(r, letters, 255) for _ in range(6)]
    for w in stems:
        ps += [w[:n] + b'!' for n in (r.randrange(20, 60), r.randrange(80, 160), 255)]
    while len(ps) < 64:
        ps.append(word(r, letters, r.randrange(6, 13)))
    r.shuffle(ps)

    def text(n):
        parts, have = [], 0
        while have < n:
            kind = r.random()
            if kind < 0.45:
                u = r.choice(units)
                part = (u * 400)[:r.randrange(1, 400)]
            elif kind < 0.8:
                part = r.choice(stems)[:r.randrange(1, 256)]
            elif kind < 0.9:
                part = r.choice(ps)
            else:
                part = word(r, letters, r.randrange(1, 200))
            part += r.choice([b'', b'!', b'*', b'-'])
            parts.append(part)
            have += len(part)
        return b''.join(parts)[:n]

    chunks = split(r, text(800000), [1, 1, 2])
    chunks += split(r, text(3200000), [1, 500, 4096, 65536, 100000])
    return show(ps, chunks)


def main():
    mode = sys.argv[1]
    if mode == 'public':
        print(json.dumps(EXAMPLES))
    elif mode == 'hidden':
        print(json.dumps(hidden(random.Random(int(sys.argv[2])))))
    elif mode == 'perf':
        sys.stdout.write(perf(random.Random(int(sys.argv[2]))))
    else:
        raise SystemExit(__doc__)


main()
