"""Reference for residue-dividends: a direct transcription of the rules, on exact integers."""
import sys

MAX = 2**64 - 1


def main():
    words = sys.stdin.read().split()
    n, q = int(words[0]), int(words[1])
    weight = [int(x) for x in words[2:2 + n]]
    total = sum(weight)     # total weight
    banked = [0] * n        # sum of the dues of all closed periods
    taken = [0] * n         # sum of all amounts paid out
    pool = 0                # pool of the current period
    received = 0            # sum of all accepted deposits
    out = []

    def dues():
        """The due of every claimant in the current period."""
        if total == 0:
            return [0] * n
        return [w * pool // total for w in weight]

    def available(i):
        due = weight[i] * pool // total if total else 0
        return banked[i] + due - taken[i]

    at = 2 + n
    for _ in range(q):
        kind, a = words[at], int(words[at + 1])
        at += 2
        if kind == 'D':
            if received + a > MAX:
                out.append('reject')
                continue
            received += a
            pool += a
            continue
        b = 0
        if kind != 'Q':
            b = int(words[at])
            at += 1
        if not 1 <= a <= n:
            out.append('reject')
            continue
        i = a - 1
        if kind == 'Q':
            out.append(str(available(i)))
        elif kind == 'T':
            paid = min(b, available(i))
            taken[i] += paid
            out.append(str(paid))
        elif total - weight[i] + b > MAX:
            out.append('reject')
        else:
            closing = dues()
            banked = [x + y for x, y in zip(banked, closing)]
            pool -= sum(closing)
            total += b - weight[i]
            weight[i] = b
            out.append(str(pool))

    closing = dues()
    left = pool - sum(closing)
    out.append(f'{sum(banked) + sum(closing) - sum(taken)} {left}')
    sys.stdout.write('\n'.join(out) + '\n')


main()
