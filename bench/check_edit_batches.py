"""Check Fire edit-distance batches against an independent bit-vector oracle.

Run python3 -B bench/check_edit_batches.py or pass a mapping of names to
levenshtein.build_grid callables to check(). Only use invalid=True for kernels
that implement Fire's input-validation contract.
"""
import argparse
import ctypes as ct
from functools import lru_cache
from itertools import combinations, permutations
import json
import platform
import random
import tempfile
from pathlib import Path

if __package__:
    from . import levenshtein as lev
else:
    import levenshtein as lev


SEED = 0xED17


def batches(rng):
    def word(n, alphabet=128):
        return bytes(rng.randrange(alphabet) for _ in range(n))

    yield 'empty', [b'', b'']
    yield 'binary-ascii', [b'', b'\0', b'\0\0', b'abc', b'a\0c', b'a\0d', b'\x7f', b'abc',
                           bytes(range(128)), bytes(reversed(range(128)))]
    yield 'max-count', [word(rng.randrange(10), 4) for _ in range(88)]
    yield 'max-distance', [b'a'*750, b'b'*750, b'a'*749, b'a'*750, b'', b'\0']
    yield 'long-shift', [b'\0\x7f'*375, b'\x7f\0'*375, b'\0\x7f'*374+b'\0', word(750)]
    # Cross vector tails, loop-unroll boundaries and narrow integer limits.
    for width in (4, 8, 16, 32, 64, 128, 256, 512):
        base = word(width, 3)
        yield f'width-{width}', [base[1:], base, base+b'\0', word(width+1, 3), word(width)]
    for i in range(20):
        alphabet = rng.choice((2, 5, 128))
        yield f'random-{i}', [word(rng.randrange(95), alphabet) for _ in range(rng.randrange(2, 9))]


@lru_cache(maxsize=2)
def fixtures(seed):
    cases = []
    for name, words in batches(random.Random(seed)):
        unordered = list(combinations(range(len(words)), 2))
        expected = {}
        for i, j in unordered:
            a, b = words[i], words[j]
            distance = lev.reference(a, b) if a and b else len(a)+len(b)
            expected[i, j] = expected[j, i] = distance
        for ordered in (0, 1):
            pairs = list(permutations(range(len(words)), 2)) if ordered else unordered
            cases.append((name, words, ordered, pairs, [expected[p] for p in pairs]))
    return cases


def evaluate(kernel, words, ordered, count, label):
    # Nonzero padding and unaligned starts exercise the length-delimited byte ABI.
    data = [b'!'*(i % 16) + w + b'~'*16 for i, w in enumerate(words)]
    buffers = [ct.create_string_buffer(b) for b in data]
    storage = (lev.Word * len(words))(*(
        lev.Word(ct.cast(ct.byref(buf, i % 16), ct.c_char_p), len(words[i]))
        for i, buf in enumerate(buffers)))
    before = bytes(storage)
    out = kernel(storage, len(words), ordered)
    if not out:
        raise AssertionError(f'{label} rejected a valid batch')
    try:
        values = out[:count]
    finally:
        lev.free(out)
    if bytes(storage) != before or any(b.raw != d+b'\0' for b, d in zip(buffers, data)):
        raise AssertionError(f'{label} modified the input')
    return values


def invalid_batches():
    def storage(*words):
        return (lev.Word * len(words))(*(lev.Word(w, len(w) if w else 0) for w in words))

    yield 'null-table', None, 2, 0
    yield 'zero-count', storage(b''), 0, 0
    yield 'one-word', storage(b'a'), 1, 1
    yield 'too-many', storage(*([b'']*89)), 89, 1
    yield 'bad-order', storage(b'a', b'b'), 2, 2
    yield 'null-data', storage(b'abc', None), 2, 1
    yield 'too-long', storage(b'a'*751, b'b'), 2, 0
    yield 'non-ascii', storage(b'', b'\x80'), 2, 0
    yield 'non-ascii-after-nul', storage(b'a', b'b', b'c\0\xff'), 3, 1


def check(kernels, *, seed=SEED, invalid=True):
    """Return per-kernel coverage. Raise on the first discrepancy, including its seed."""
    if not kernels:
        raise ValueError('provide at least one kernel')
    cases = fixtures(seed)
    rejected = list(invalid_batches()) if invalid else []
    for name, kernel in kernels.items():
        for batch, words, ordered, pairs, expected in cases:
            label = f'{name} seed={seed} batch={batch} ordered={ordered}'
            got = evaluate(kernel, words, ordered, len(pairs), label)
            if got != expected:
                k = next(i for i, value in enumerate(expected) if got[i] != value)
                raise AssertionError(f'{label} pair={pairs[k]} got {got[k]}, expected {expected[k]}')
        for batch, storage, count, ordered in rejected:
            out = kernel(storage, count, ordered)
            if out:
                lev.free(out)
                raise AssertionError(f'{name} accepted invalid batch {batch}')
    return dict(seed=seed, kernels=list(kernels), batches_per_kernel=len(cases),
                distances_per_kernel=sum(len(case[-1]) for case in cases),
                rejections_per_kernel=len(rejected))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=int, default=SEED)
    args = parser.parse_args()
    if not (lev.BUILD / 'firec').is_file():
        parser.error('bootstrap Fire first with ./bootstrap/build.sh --seed')
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        print('SKIP: --grid requires Apple Silicon macOS')
        raise SystemExit(0)
    with tempfile.TemporaryDirectory(dir=lev.BUILD) as tmp:
        scalar, neon, _ = lev.build_grid(Path(tmp), metal=False)
        print(json.dumps(check({'Fire scalar': scalar, 'Fire NEON': neon}, seed=args.seed)))
