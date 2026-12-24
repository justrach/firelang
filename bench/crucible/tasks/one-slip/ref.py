"""Reference for one-slip: exact prefix sums, then the only place where each kind of repair can sit."""
import sys
from bisect import bisect_left


def main():
    words = sys.stdin.read().split()
    p, m, n, q = (int(x) for x in words[:4])
    tape = [0] + [int(x) for x in words[4:4 + n]]   # tape[1] is the first symbol

    plain = [0] * (n + 1)       # plain[j] = tape[1] + ... + tape[j], not reduced
    weighted = [0] * (n + 1)    # weighted[j] = 1 * tape[1] + ... + j * tape[j], not reduced
    for j in range(1, n + 1):
        plain[j] = plain[j - 1] + tape[j]
        weighted[j] = weighted[j - 1] + j * tape[j]

    drops = {}                  # (tape[j] - tape[j + 1]) mod p -> all such j, ascending
    for j in range(1, n):
        drops.setdefault((tape[j] - tape[j + 1]) % p, []).append(j)

    def judge(s, k, want_a, want_b):
        before = s - 1          # position i of the message is tape[before + i]
        total = plain[before + k] - plain[before]
        a = total % p
        b = (weighted[before + k] - weighted[before] - before * total) % p
        if (a, b) == (want_a, want_b):
            return 'CLEAN'
        if want_a >= p or want_b >= p:
            return 'BEYOND'
        # A repair has to add add_a to the first sum and add_b to the second one, both mod p.
        add_a = (want_a - a) % p
        add_b = (want_b - b) % p

        if add_a == 0:
            # A substitution that leaves the first sum alone leaves the second one alone too, so only
            # swaps are left. Swapping i and i + 1 adds (symbol i) - (symbol i + 1) to the second sum.
            places = drops.get(add_b, [])
            at = bisect_left(places, s)
            hits = [j for j in places[at:at + 2] if j + 1 <= before + k]
            if len(hits) > 1:
                return 'AMBIGUOUS'
            return f'SWAP {hits[0] - before}' if hits else 'BEYOND'

        # A swap never changes the first sum, so only substitutions are left. Adding d to symbol i adds
        # d to the first sum and i * d to the second one. Positions are below p, so i is unique.
        i = add_b * pow(add_a, -1, p) % p
        if not 1 <= i <= k:
            return 'BEYOND'
        v = (tape[before + i] + add_a) % p      # the other values with the same effect are v + p, v + 2p, ...
        if v > m:
            return 'BEYOND'
        if v + p <= m:
            return 'AMBIGUOUS'
        return f'SUB {i} {v}'

    out = []
    for at in range(4 + n, 4 + n + 4 * q, 4):
        out.append(judge(*(int(x) for x in words[at:at + 4])) + '\n')
    sys.stdout.write(''.join(out))


main()
