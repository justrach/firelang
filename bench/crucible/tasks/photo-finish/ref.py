#!/usr/bin/env python3
"""Reference for photo-finish: every claim is applied one after the other, in input order."""
import sys

MASK = (1 << 64) - 1
STEP = 0x9E3779B97F4A7C15
MUL1 = 0xBF58476D1CE4E5B9
MUL2 = 0x94D049BB133111EB
FLIP = MASK     # an id is stored with all bits flipped, so that a lower id gives a larger key


def mix(z):
    z = ((z ^ (z >> 30)) * MUL1) & MASK
    z = ((z ^ (z >> 27)) * MUL2) & MASK
    return z ^ (z >> 31)


def key(score, ident):
    """One integer per claim. The larger key is the better claim: high score, then low id."""
    return (score << 64) | (ident ^ FLIP)


def unkey(k):
    return k >> 64, (k & MASK) ^ FLIP


def main():
    text = sys.stdin.read().split()
    threads, slots, shown, blocks = map(int, text[:4])
    pos = 4
    best = [-1] * slots     # -1 is worse than the key of any claim: no claim yet
    second = [-1] * slots
    void = 0

    def claim(slot, k):
        if k > best[slot]:
            second[slot] = best[slot]
            best[slot] = k
        elif k > second[slot]:
            second[slot] = k

    for _ in range(blocks):
        kind = text[pos]
        count = int(text[pos + 1])
        if kind == 'L':
            pos += 2
            for _ in range(count):
                slot, score, ident = map(int, text[pos:pos + 3])
                pos += 3
                if slot >= slots:
                    void += 1
                    continue
                claim(slot, key(score, ident))
        else:
            seed, first, modulus = map(int, text[pos + 2:pos + 5])
            pos += 5
            for i in range(count):
                a = mix((seed + i * STEP) & MASK)
                b = mix((a + STEP) & MASK)
                score = b % modulus if modulus else b
                claim(a % slots, key(score, first ^ i))

    out = []
    photo = digest = 0
    for s in range(slots):
        ranked = [unkey(k) for k in (best[s], second[s]) if k >= 0]
        if len(ranked) == 2 and ranked[0][0] == ranked[1][0]:
            photo += 1
        numbers = [v for pair in ranked for v in pair]
        w = 1
        for v in [s, len(ranked)] + numbers:
            w = mix(w ^ v)
        digest = (digest + w) & MASK
        if s < shown:
            out.append(' '.join(map(str, [s] + numbers)))
    out += [f'photo {photo}', f'void {void}', f'digest {digest}']
    sys.stdout.write('\n'.join(out) + '\n')


if __name__ == '__main__':
    main()
