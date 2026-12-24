"""Reference for leaky-hierarchy: exact integers, with every level counted in units of 1/d token."""
import sys

END = 2**64 - 1     # the last time


def main():
    words = iter(sys.stdin.read().split())

    def number():
        return int(next(words))

    n, q = number(), number()
    # Index 0 is unused, because parent 0 means "no parent".
    parent, full, num, den = [0], [0], [0], [1]     # full is capacity * d
    for _ in range(n):
        f, c, p, d = number(), number(), number(), number()
        parent.append(f)
        full.append(c * d)
        num.append(p)
        den.append(d)
    units = full[:]         # level * d of each bucket ...
    seen = [0] * (n + 1)    # ... at this time
    now = 0
    out = []

    def units_at(k, t):
        """The units in bucket k at time t >= seen[k], if no command touches it before."""
        return min(full[k], units[k] + num[k] * (t - seen[k]))

    def settle(k):
        units[k] = units_at(k, now)
        seen[k] = now

    def chain(b):
        found = []
        while b:
            found.append(b)
            b = parent[b]
        return found

    def payable(path, t):
        """The number of whole tokens that the buckets of a chain can pay at time t."""
        total = 0
        for k in path:
            total += units_at(k, t) // den[k]
        return total

    def show(k):
        out.append('%d %d' % divmod(units[k], den[k]))

    for _ in range(q):
        kind, t, b = next(words), number(), number()
        now = max(now, t)
        if kind == 'S':
            c, p, d = number(), number(), number()
            settle(b)
            units[b] = min(units[b] * d // den[b], c * d)
            full[b], num[b], den[b] = c * d, p, d
            show(b)
            continue
        a = number()
        path = chain(b)
        for k in path:
            settle(k)
        if kind == 'T':
            if payable(path, now) < a:
                out.append('deny')
                continue
            left = a
            for k in path:
                paid = min(left, units[k] // den[k])
                units[k] -= paid * den[k]
                left -= paid
                if k == b:
                    borrowed = left
            out.append(str(borrowed))
        elif kind == 'P':
            left = a
            for k in path:
                room = (full[k] - units[k]) // den[k]
                accepted = min(left, room)
                units[k] += accepted * den[k]
                left -= accepted
            out.append(str(left))
        elif payable(path, END) < a:
            out.append('never')
        else:
            low, high = now, END    # payable never falls over time
            while low < high:
                middle = (low + high) // 2
                if payable(path, middle) >= a:
                    high = middle
                else:
                    low = middle + 1
            out.append(str(low))

    for k in range(1, n + 1):
        settle(k)
        show(k)
    sys.stdout.write('\n'.join(out) + '\n')


main()
